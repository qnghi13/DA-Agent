"""Group comparisons and distributions (ADR 0065). Expected numbers come from scipy and statsmodels
on the same small inputs. They run in process here; in production, in the sandbox."""

from pathlib import Path
from typing import Any

import duckdb
import pytest

from da_agent.storage.stats import StatsError, run_stats

A = [10, 12, 14, 16, 18]
B = [20, 30, 40, 50, 60]
C = [11, 13, 15, 17, 19]
TIGHT, SPREAD = [10, 11] * 20, [10, 14, 18, 10]
DOUBLES = [2**k for k in range(12)]

Rows = list[tuple[Any, Any]]


@pytest.fixture
def run(tmp_path: Path):
    """Run one analysis over (g, v) rows."""

    def _run(kind: str, rows: Rows, value_type: str = "DOUBLE", x: str = "g", **options: Any):
        path = tmp_path / "dataset.duckdb"
        with duckdb.connect(str(path)) as connection:
            connection.execute(f"CREATE OR REPLACE TABLE t (g VARCHAR, v {value_type})")
            # One statement: DuckDB's executemany takes seconds for a few thousand rows.
            names, values = ([row[i] for row in rows] for i in (0, 1))
            connection.execute("INSERT INTO t SELECT unnest(?), unnest(?)", [names, values])
        return run_stats(path, kind, "SELECT g, v FROM t", x, "v",
                         data_start=None, data_end=None, **options)  # fmt: skip

    return _run


@pytest.fixture
def compare(run):
    def _compare(groups: dict[str, list[Any]], extra: Rows | None = None, **options: Any):
        rows = [(name, value) for name, values in groups.items() for value in values]
        return run("compare_groups", rows + (extra or []), **options)

    return _compare


@pytest.fixture
def shape(run):
    def _shape(values, **options: Any):
        return run("distribution", [("all", value) for value in values], **options)

    return _shape


def codes(result: dict[str, Any]) -> set[str]:
    return {note["code"] for note in result["notes"]}


def params(result: dict[str, Any], code: str) -> dict[str, Any]:
    return next(note["params"] for note in result["notes"] if note["code"] == code)


def test_two_groups_get_welch_and_the_size_of_the_difference(compare) -> None:
    s = compare({"a": A, "b": B})["summary"]

    assert (s["test"], s["statistic"], s["p_value"]) == ("welch", 3.6056, 0.0199)
    assert s["significant"] is True
    assert (s["highest"], s["lowest"]) == ("b", "a")
    assert (s["difference"], s["difference_percent"]) == (26, 185.71)
    assert (s["ci_low"], s["ci_high"]) == (6.55, 45.45)
    assert (s["groups"], s["rows"]) == (2, 10)


def test_three_groups_get_welch_anova_without_an_interval(compare) -> None:
    result = compare({"a": A, "b": B, "c": C})

    s = result["summary"]
    assert (s["test"], s["statistic"], s["p_value"], s["groups"]) == ("welch", 5.9493, 0.0298, 3)
    assert "ci_low" not in s
    assert result["table"]["columns"] == ["g", "rows", "mean", "median", "std"]
    assert [row[0] for row in result["table"]["rows"]] == ["b", "c", "a"]
    assert result["table"]["rows"][2] == ["a", 5, 14, 14, 3.16]


@pytest.mark.parametrize(
    ("test", "names", "statistic", "p_value"),
    [
        ("student", "ab", 3.6056, 0.0069),
        ("mann_whitney", "ab", 25.0, 0.0079),
        ("anova", "abc", 12.0556, 0.0013),
        ("kruskal", "abc", 9.5, 0.0087),
    ],
)
def test_a_named_test_is_the_one_that_runs(
    compare, test: str, names: str, statistic: float, p_value: float
) -> None:
    groups = {name: {"a": A, "b": B, "c": C}[name] for name in names}

    s = compare(groups, test=test)["summary"]

    assert (s["test"], s["statistic"], s["p_value"]) == (test, statistic, p_value)


def test_a_named_test_that_disagrees_with_welch_says_so(compare) -> None:
    result = compare({"a": TIGHT, "b": SPREAD}, test="student")

    s = result["summary"]
    assert (s["p_value"], s["default_test"], s["default_p_value"]) == (0.0001, "welch", 0.2828)
    assert params(result, "default_disagrees") == {
        "test": "student",
        "p_value": 0.0001,
        "default_test": "welch",
        "default_p_value": 0.2828,
    }
    agreeing = compare({"a": A, "b": B}, test="student")
    assert "default_disagrees" not in codes(agreeing)
    assert "default_test" not in agreeing["summary"]


def test_a_group_that_never_varies_still_gets_a_test_for_unequal_spread(compare) -> None:
    """A channel with no cancelled order: Welch's ANOVA divides by its zero variance."""
    result = compare({"a": [0, 0, 0, 0], "b": [0, 1, 0, 1], "c": [1, 1, 0, 1]})

    assert (result["summary"]["test"], result["summary"]["p_value"]) == (
        "brown_forsythe",
        0.1303,
    )
    assert "welch_undefined" in codes(result)


def test_a_tiny_constant_group_does_not_make_noise_significant(compare) -> None:
    """Classical ANOVA, which assumes equal spread, calls these groups different (p < 0.01)."""
    wide = [115 + 60 * (-1) ** i for i in range(40)]  # 1.6 standard errors from steady
    groups = {"steady": [95, 105] * 250, "wide": wide, "new": [100, 100]}

    assert compare(groups, test="anova")["summary"]["significant"] is True
    result = compare(groups)
    assert result["summary"]["significant"] is False
    assert "welch_undefined" in codes(result)


SHOPEE = [*range(40, 60), 900, 950]  # mean 129.09, median 50.5
STORE = list(range(55, 77))  # mean and median 65.5


@pytest.mark.parametrize("test", ["mann_whitney", "kruskal"])
def test_a_rank_test_names_the_group_with_higher_ranks_not_the_higher_mean(
    compare, test: str
) -> None:
    result = compare({"shopee": SHOPEE, "store": STORE}, test=test)

    s = result["summary"]
    assert (s["compares"], s["significant"]) == ("ranks", True)
    assert (s["highest"], s["lowest"]) == ("store", "shopee")
    assert (s["highest_median"], s["lowest_median"]) == (65.5, 50.5)
    # An average difference points the other way here, so it is not offered.
    assert not {"difference", "difference_percent", "ci_low", "ci_high"} & set(s)
    assert params(result, "means_differ") == {"highest": "shopee"}


def test_a_rank_test_that_agrees_with_the_means_has_no_warning(compare) -> None:
    result = compare({"a": A, "b": B}, test="mann_whitney")

    assert "means_differ" not in codes(result)
    assert compare({"a": A, "b": B})["summary"]["compares"] == "means"


@pytest.mark.parametrize("value_type", ["INTERVAL", "DATE", "TIMESTAMP"])
def test_durations_and_dates_are_not_numbers(run, value_type: str) -> None:
    """Read as numbers they are nanoseconds, and a missing one is the smallest integer."""
    text = {"INTERVAL": "{} minutes", "DATE": "2026-01-{:02}", "TIMESTAMP": "2026-01-{:02} 10:00"}
    rows = [(g, text[value_type].format(i)) for g in "ab" for i in range(1, 11)] + [("a", None)]

    for kind in ("compare_groups", "distribution"):
        with pytest.raises(StatsError, match="date_diff"):
            run(kind, rows, value_type=value_type)


def test_the_numbers_an_answer_cites_are_in_the_summary(compare, shape) -> None:
    """Tracing reads the summary: the threshold, the interval's level, and "below 0.0001"."""
    s = compare({"a": range(100), "b": range(500, 600)})["summary"]
    assert (s["p_value"], s["p_below"]) == (0.0, 0.0001)
    assert (s["alpha"], s["confidence_percent"]) == (0.05, 95)
    assert "p_below" not in compare({"a": A, "b": B})["summary"]
    assert shape([1] * 50 + [900])["summary"]["p_below"] == 0.0001


@pytest.mark.parametrize("kind", ["compare_groups", "distribution"])
def test_too_many_rows_are_sampled_not_averaged(run, tmp_path: Path, kind: str) -> None:
    run("distribution", [("a", i) for i in range(10)])
    sql = "SELECT (i % 2)::VARCHAR AS g, i AS v FROM range(1_100_000) r(i)"

    with pytest.raises(StatsError, match="USING SAMPLE") as refused:
        run_stats(tmp_path / "dataset.duckdb", kind, sql, "g", "v", data_start=None, data_end=None)
    assert "aggregate" not in str(refused.value)


def test_rows_that_cannot_count_are_left_out_with_notes(compare) -> None:
    extra = [(None, 5), (" ", 6), ("a", None), ("b", float("inf")), ("lonely", 7)]

    result = compare({"a": A, "b": B}, extra)

    assert (result["summary"]["p_value"], result["summary"]["rows"]) == (0.0199, 10)
    assert params(result, "missing_groups") == {"count": 2, "column": "g"}
    assert params(result, "rows_without_value") == {"count": 2}
    assert params(result, "single_row_groups") == {"count": 1}


def test_a_boolean_y_counts_as_one_and_zero(compare) -> None:
    groups = {"a": [True, False, True, False], "b": [True, None, True, False]}

    result = compare(groups, value_type="BOOLEAN")

    assert [row[:3] for row in result["table"]["rows"]] == [["b", 3, 0.6667], ["a", 4, 0.5]]


@pytest.mark.parametrize(
    ("groups", "test", "fragment"),
    [
        ({"a": [5], "b": [7]}, None, "one row per"),
        ({"a": A}, None, "at least 2 groups"),
        ({"a": [1, 1], "b": [2, 2]}, None, "varies"),
        ({"a": A, "b": B, "c": C}, "student", "anova"),
        ({"a": A, "b": B, "c": C}, "mann_whitney", "kruskal"),
    ],
)
def test_unusable_groups_are_refused(compare, groups, test: str | None, fragment: str) -> None:
    with pytest.raises(StatsError, match=fragment):
        compare(groups, test=test)


def test_fifty_one_groups_are_refused(compare) -> None:
    assert compare({f"g{i}": [i, i + 1] for i in range(50)})["summary"]["groups"] == 50
    with pytest.raises(StatsError, match="50"):
        compare({f"g{i}": [i, i + 1] for i in range(51)})


def test_small_groups_are_noted(compare) -> None:
    assert params(compare({"a": A, "b": B}), "small_groups") == {"count": 2}
    assert "small_groups" not in codes(compare({"a": range(30), "b": range(5, 35)}))


def test_a_symmetric_column_is_described(shape) -> None:
    result = shape(range(1, 21))

    s = result["summary"]
    assert (s["test"], s["statistic"], s["p_value"]) == ("shapiro", 0.9604, 0.5514)
    assert s["normal"] is True
    assert (s["shape"], s["skewness"], s["kurtosis"]) == ("symmetric", 0.0, -1.206)
    assert (s["rows"], s["mean"], s["median"], s["std"]) == (20, 10.5, 10.5, 5.92)
    assert (s["min"], s["p25"], s["p75"], s["max"]) == (1, 5.75, 15.25, 20)
    assert result["table"] is None


def test_a_skewed_column_is_not_normal(shape) -> None:
    s = shape(DOUBLES)["summary"]

    assert (s["shape"], s["skewness"], s["kurtosis"]) == ("right-skewed", 2.0343, 2.9898)
    assert (s["statistic"], s["p_value"]) == (0.6336, 0.0002)
    assert s["normal"] is False
    assert shape([-v for v in DOUBLES])["summary"]["shape"] == "left-skewed"


def test_ks_says_its_limits_and_when_shapiro_disagrees(shape) -> None:
    result = shape(DOUBLES, test="ks")

    assert (result["summary"]["p_value"], result["summary"]["normal"]) == (0.1736, True)
    assert result["summary"]["default_test"] == "shapiro"
    assert {"ks_estimated", "default_disagrees"} <= codes(result)


def test_dagostino_runs_when_named(shape) -> None:
    s = shape(DOUBLES, test="dagostino")["summary"]

    assert (s["test"], s["statistic"], s["p_value"]) == ("dagostino", 18.1005, 0.0001)


def test_a_large_sample_is_noted(shape) -> None:
    assert params(shape(range(5001)), "large_sample") == {"rows": 5001}
    assert "large_sample" not in codes(shape(range(5000)))


@pytest.mark.parametrize(("values", "fragment"), [(range(7), "8"), ([3] * 8, "same")])
def test_too_few_or_constant_values_are_refused(shape, values, fragment: str) -> None:
    with pytest.raises(StatsError, match=fragment):
        shape(values)


def test_small_values_keep_their_digits(shape) -> None:
    s = shape([k / 1000 for k in range(1, 21)])["summary"]

    assert (s["mean"], s["std"]) == (0.0105, 0.005916)


def test_a_distribution_ignores_x(shape) -> None:
    assert shape(range(1, 21), x="nope")["summary"]["rows"] == 20


def test_a_test_of_the_other_kind_is_refused(compare, shape) -> None:
    with pytest.raises(StatsError, match="welch"):
        compare({"a": A, "b": B}, test="shapiro")
    with pytest.raises(StatsError, match="shapiro"):
        shape(range(20), test="welch")
