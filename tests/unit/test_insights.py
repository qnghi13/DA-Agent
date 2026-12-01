"""Insight cards: code scans fixed analyses on the roles a model named (design 2026-12-01)."""

import datetime as dt
from pathlib import Path
from typing import Any

import duckdb
import pytest
import sqlglot

from da_agent.ingestion.build import BuildReport, ColumnBuild, TableBuild
from da_agent.ingestion.spec import DatasetSpec, InsightRoles, MeasureRole
from da_agent.runner.runner import StatsResult
from da_agent.storage.sqlite_dataset import QueryError
from da_agent.storage.stats import StatsError, run_stats
from da_agent.worker.insights import (
    base_sql,
    compute_cards,
    insights_summary,
    whole_months,
)

ROLES = InsightRoles(
    table="orders", date="order_date", measure=MeasureRole(column="order", label="doanh thu"),
    dimensions=["branch"], counted=["completed", "in_progress"], group_column="status_group",
)  # fmt: skip


def report(start: str = "2025-01-01", end: str = "2025-12-20", grouped: bool = True) -> BuildReport:
    columns = [
        ColumnBuild(name="order_date", source="Ngày", type="date", min_value=start, max_value=end),
        ColumnBuild(name="branch", source="CN", type="text", values=["Q1", "Q3"]),
        ColumnBuild(name="order", source="Doanh thu", type="money"),
    ]
    if grouped:
        columns += [
            ColumnBuild(name="status", source="TT", type="text", values=["Xong", "Huỷ"],
                        status_groups={"Xong": "completed", "Huỷ": "cancelled"}),
            ColumnBuild(name="status_group", source="TT", type="text",
                        values=["completed", "cancelled"]),
        ]  # fmt: skip
    return BuildReport(tables=[TableBuild(name="orders", source="don", rows=300, columns=columns)])


def test_base_sql_quotes_names_and_filters_counted_groups() -> None:
    sql = base_sql(ROLES, "status_group")

    tree = sqlglot.parse_one(sql, read="duckdb")
    assert 'SUM("order")' in sql
    assert tree.find(sqlglot.exp.In) is not None
    assert "'completed'" in sql and "'cancelled'" not in sql


def test_base_sql_without_counted_groups_has_no_filter() -> None:
    roles = ROLES.model_copy(update={"counted": []})

    assert "WHERE" not in base_sql(roles, None).upper()


def test_whole_months_need_the_first_and_last_day() -> None:
    months = whole_months(dt.date(2025, 1, 15), dt.date(2025, 4, 30))

    assert months == [
        (dt.date(2025, 2, 1), dt.date(2025, 2, 28)),
        (dt.date(2025, 3, 1), dt.date(2025, 3, 31)),
        (dt.date(2025, 4, 1), dt.date(2025, 4, 30)),
    ]
    assert whole_months(dt.date(2025, 1, 2), dt.date(2025, 1, 30)) == []


class Scripted:
    """A StatsDataset whose results are set per kind."""

    dialect = "DuckDB"

    def __init__(self, results: dict[str, StatsResult | Exception]) -> None:
        self.results = results
        self.calls: list[dict[str, Any]] = []

    def stats(self, kind, sql, x, y, **options) -> StatsResult:
        self.calls.append({"kind": kind, "sql": sql, "x": x, "y": y, **options})
        found = self.results.get(kind)
        if isinstance(found, Exception):
            raise found
        return found or StatsResult(status="error", error="no result", error_kind="analysis")


def change(percent: float) -> StatsResult:
    summary = {
        "before": {"start": "2025-10-01", "end": "2025-10-31", "total": 1000},
        "after": {"start": "2025-11-01", "end": "2025-11-30", "total": 1000 * (1 + percent / 100)},
        "change_percent": percent,
        "top": {"dimension": "branch", "segment": "Q1", "change": -80, "share_percent": 80.0},
    }
    table = {"columns": ["dimension"], "rows": [["x"]] * 30, "truncated": False}
    return StatsResult(status="ok", kind="explain_change", summary=summary, table=table)


TREND = StatsResult(
    status="ok", kind="trend", summary={"direction": "increasing", "grain": "month"}
)
FLAT = StatsResult(status="ok", kind="trend", summary={"direction": "no clear trend"})


def outliers(*scores: float) -> StatsResult:
    rows = [[f"2025-12-{i + 1:02d}", 9000, z, "high"] for i, z in enumerate(scores)]
    table = {"columns": ["period", "value", "robust_z", "side"], "rows": rows, "truncated": False}
    summary = {"outliers": len(scores), "threshold": 3.5}
    return StatsResult(status="ok", kind="outliers", summary=summary, table=table)


OUTLIERS = outliers(20.0, 8.0)


def test_cards_are_ranked_and_capped_at_three() -> None:
    dataset = Scripted({"explain_change": change(-12), "trend": TREND, "outliers": OUTLIERS})

    found = compute_cards(dataset, ROLES, report())

    assert [card["kind"] for card in found["cards"]] == ["trend", "outliers", "explain_change"]
    assert all(card["arguments"]["y"] == "doanh thu" for card in found["cards"])
    assert len(found["cards"][2]["table"]["rows"]) <= 10


def test_a_large_change_ranks_first() -> None:
    dataset = Scripted({"explain_change": change(-60), "trend": TREND, "outliers": OUTLIERS})

    assert compute_cards(dataset, ROLES, report())["cards"][0]["kind"] == "explain_change"


def test_a_change_under_ten_percent_and_a_flat_trend_are_left_out() -> None:
    dataset = Scripted({"explain_change": change(-4), "trend": FLAT, "outliers": OUTLIERS})

    assert [card["kind"] for card in compute_cards(dataset, ROLES, report())["cards"]] == [
        "outliers"
    ]


@pytest.mark.parametrize("scores", [(), (9.0,) * 6, (4.0, 5.0, 3.6)])
def test_no_strong_or_too_many_unusual_days_are_left_out(scores: tuple[float, ...]) -> None:
    dataset = Scripted({"outliers": outliers(*scores)})

    assert compute_cards(dataset, ROLES, report())["cards"] == []


def test_only_days_far_outside_the_usual_make_the_card() -> None:
    """A seasonal December (z 3.5 to 5) next to one real spike (z 20): only the spike shows."""
    dataset = Scripted({"outliers": outliers(20.0, 5.0, 3.8, 3.7, 3.6, 3.5)})

    [card] = compute_cards(dataset, ROLES, report())["cards"]

    assert [row[2] for row in card["table"]["rows"]] == [20.0]
    assert card["summary"]["outliers"] == 1


def test_a_failed_or_refused_analysis_skips_only_it() -> None:
    dataset = Scripted({"explain_change": QueryError("boom", "engine"), "outliers": OUTLIERS})

    found = compute_cards(dataset, ROLES, report())

    assert [card["kind"] for card in found["cards"]] == ["outliers"]
    assert {skip["kind"] for skip in found["skipped"]} >= {"explain_change", "trend"}


def test_short_data_gives_no_change_or_trend() -> None:
    dataset = Scripted({"explain_change": change(-50), "trend": TREND, "outliers": OUTLIERS})

    found = compute_cards(dataset, ROLES, report("2025-10-20", "2025-11-30"))

    assert [call["kind"] for call in dataset.calls] == ["outliers"]
    assert [card["kind"] for card in found["cards"]] == ["outliers"]


def test_the_change_compares_the_last_two_whole_months() -> None:
    dataset = Scripted({})

    compute_cards(dataset, ROLES, report("2025-01-01", "2025-12-20"))

    [call] = [c for c in dataset.calls if c["kind"] == "explain_change"]
    assert (call["before"].start, call["after"].end) == (
        dt.date(2025, 10, 1),
        dt.date(2025, 11, 30),
    )
    assert call["dimensions"] == ["branch"]


def test_no_dimensions_means_no_change_card() -> None:
    dataset = Scripted({"explain_change": change(-50)})

    compute_cards(dataset, ROLES.model_copy(update={"dimensions": []}), report())

    assert "explain_change" not in [call["kind"] for call in dataset.calls]


def test_roles_for_a_missing_table_give_a_reason() -> None:
    found = compute_cards(Scripted({}), ROLES.model_copy(update={"table": "gone"}), report())

    assert found["cards"] == [] and found["reason"]


class InProcess:
    """Runs the analyses in this process on a DuckDB file, as the sandbox would."""

    dialect = "DuckDB"

    def __init__(self, path: Path, start: dt.date, end: dt.date) -> None:
        self.path, self.start, self.end = path, start, end

    def stats(self, kind, sql, x, y, *, dimensions=(), before=None, after=None, **_):
        span = lambda s: (s.start, s.end) if s else None  # noqa: E731
        try:
            found = run_stats(
                self.path, kind, sql, x, y, data_start=self.start, data_end=self.end,
                dimensions=dimensions, before=span(before), after=span(after),
            )  # fmt: skip
        except StatsError as error:
            return StatsResult(status="error", error=str(error), error_kind=error.kind)
        return StatsResult(status="ok", **found)


def test_cards_on_real_data_find_a_planted_drop(tmp_path: Path) -> None:
    """Daily sales over 2025 with noise, Q1 falls by 40% in November, one day sells ten times,
    and large cancelled orders that must not count."""
    path = tmp_path / "dataset.duckdb"
    with duckdb.connect(str(path)) as connection:
        connection.execute(
            """
            CREATE TABLE orders AS
            SELECT DATE '2025-01-01' + (i // 2)::INT AS order_date,
                   CASE WHEN i % 2 = 0 THEN 'Q1' ELSE 'Q3' END AS branch,
                   CASE WHEN i % 2 = 0 AND (DATE '2025-01-01' + (i // 2)::INT) >= DATE '2025-11-01'
                        THEN 60 WHEN i // 2 = 200 THEN 1000 ELSE 100 END
                       + (i * 37 % 41) AS "order",
                   'completed' AS status_group
            FROM range(708) AS r(i)
            UNION ALL
            SELECT DATE '2025-01-05' + (30 * i)::INT, 'Q1', 5000, 'cancelled' FROM range(11) AS r(i)
            """
        )
    data = report("2025-01-01", "2025-12-24")
    dataset = InProcess(path, dt.date(2025, 1, 1), dt.date(2025, 12, 24))

    found = compute_cards(dataset, ROLES, data)

    kinds = {card["kind"]: card for card in found["cards"]}
    assert kinds["explain_change"]["summary"]["top"]["segment"] == "Q1"
    assert kinds["explain_change"]["summary"]["change_percent"] < -10
    assert "outliers" in kinds


def test_insights_summary_never_raises() -> None:
    class Broken:
        def stats(self, request: Any) -> StatsResult:
            raise RuntimeError("runner down")

        def query(self, request: Any) -> Any:
            raise RuntimeError("runner down")

    spec = DatasetSpec(tables=[], insight_roles=ROLES)

    found = insights_summary(Broken(), "shop", spec, report())  # type: ignore[arg-type]

    assert found["cards"] == []


def test_no_roles_gives_no_cards() -> None:
    found = insights_summary(None, "shop", DatasetSpec(tables=[]), report())  # type: ignore[arg-type]

    assert found == {"cards": [], "reason": "no roles"}


def test_names_like_the_query_aliases_stay_apart() -> None:
    roles = ROLES.model_copy(update={"dimensions": ["day", "value"]})

    tree = sqlglot.parse_one(base_sql(roles, "status_group"), read="duckdb")

    names = [select.alias_or_name for select in tree.selects]
    assert len(set(names)) == len(names)
    assert {"day", "value"} <= set(names)


def test_the_change_reads_only_the_two_months() -> None:
    dataset = Scripted({})

    compute_cards(dataset, ROLES, report("2023-01-01", "2025-12-20"))

    [call] = [c for c in dataset.calls if c["kind"] == "explain_change"]
    assert "2025-10-01" in call["sql"] and "2025-11-30" in call["sql"]


@pytest.mark.parametrize("totals", [(0, 500), (1000, 0)])
def test_a_change_from_or_to_nothing_is_left_out(totals: tuple[float, float]) -> None:
    result = change(-100)
    result.summary["before"]["total"], result.summary["after"]["total"] = totals
    dataset = Scripted({"explain_change": result})

    found = compute_cards(dataset, ROLES, report())

    assert found["cards"] == []
    assert any("total" in skip["reason"] for skip in found["skipped"])


def test_the_named_group_column_filters_the_rows() -> None:
    roles = ROLES.model_copy(update={"group_column": "status_group"})
    two = report()
    paid = [
        ColumnBuild(name="paid", source="P", type="text", values=["a", "b"],
                    status_groups={"a": "completed", "b": "in_progress"}),
        ColumnBuild(name="paid_group", source="P", type="text", values=["completed"]),
    ]  # fmt: skip
    two.tables[0].columns[:0] = paid
    dataset = Scripted({})

    compute_cards(dataset, roles, two)

    assert all('"status_group" IN' in call["sql"] for call in dataset.calls)
