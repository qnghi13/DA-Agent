"""Statistical tests: is a difference between groups real, and what shape is a column. See
docs/design/2026-12-26-statistical-tests.md.

Code runs Welch's test, or Shapiro-Wilk for a distribution, unless the question names another test.
The default then still runs, and the result says when the two disagree, so a wrongly named test is
visible. The size of a difference is always given, because in a large dataset any difference is
significant. Runs in the sandbox.
"""

import math
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from da_agent.storage.stats import (
    SIGNIFICANCE,
    Note,
    StatsError,
    cell,
    note,
    numbers,
    rounded,
    table,
)

GROUP_TESTS = ("welch", "student", "anova", "mann_whitney", "kruskal")
SHAPE_TESTS = ("shapiro", "ks", "dagostino")
MIN_GROUPS, MAX_GROUPS = 2, 50
SMALL_GROUP = 30
MIN_VALUES = 8
# Tests on ranks: they say which group tends to be higher, not which has the higher average.
RANK_TESTS = ("mann_whitney", "kruskal")
CONFIDENCE_PERCENT = 95
# The smallest p-value shown; anything rounding to 0 is "below" it.
P_FLOOR = 0.0001
# scipy: above this many values, the p-value of Shapiro-Wilk may not be accurate.
SHAPIRO_ROWS = 5_000
SYMMETRIC = 0.5

Values = NDArray[np.float64]
# A test's statistic and its p-value.
Outcome = tuple[float, float]

GROUP_METHODS = {
    "student": "Student's t-test, two-sided, which assumes equal spread",
    "anova": "one-way ANOVA, which assumes equal spread",
    "brown_forsythe": "Brown-Forsythe's ANOVA of means, which does not assume equal spread",
    "mann_whitney": "Mann-Whitney U test on ranks, two-sided",
    "kruskal": "Kruskal-Wallis test on ranks",
}
SHAPE_METHODS = {
    "shapiro": "Shapiro-Wilk normality test",
    "ks": "Kolmogorov-Smirnov test against a normal distribution with the column's mean and "
    "standard deviation",
    "dagostino": "D'Agostino-Pearson normality test",
}


def measured(value: float) -> float | None:
    """A value in the column's units: 2 decimals from 1 upwards, 4 significant digits below, so a
    mean of 0.0031 does not become 0."""
    if not math.isfinite(value) or abs(value) >= 1:
        return rounded(value)
    return float(f"{value:.4g}")


def _add_p_values(summary: dict[str, Any], p_value: float) -> None:
    """The p-value and the constants an answer cites with it, because tracing reads the summary."""
    summary |= {"p_value": rounded(p_value, 4), "alpha": SIGNIFICANCE}
    if summary["p_value"] == 0:
        summary["p_below"] = P_FLOOR


def _finite(frame: pd.DataFrame, y: str) -> Values:
    """y as floats, NaN where it is missing, not a number, or infinite."""
    values = numbers(frame, y)
    return np.where(np.isfinite(values), values, np.nan)


def _choice(test: str | None, allowed: tuple[str, ...]) -> str | None:
    if test is not None and test not in allowed:
        raise StatsError(f"test must be one of {list(allowed)}")
    return test


def _versus_default(
    summary: dict[str, Any], default: str, p_default: float, p_value: float, notes: list[Note]
) -> None:
    """Say so when the named test and the default fall on opposite sides of the threshold. The
    summary holds the default's p-value too, because tracing reads the summary, not the notes."""
    if (p_value < SIGNIFICANCE) == (p_default < SIGNIFICANCE):
        return
    summary |= {"default_test": default, "default_p_value": rounded(p_default, 4)}
    if summary["default_p_value"] == 0:
        summary["p_below"] = P_FLOOR
    params = {key: summary[key] for key in ("test", "p_value", "default_test", "default_p_value")}
    text = (
        f"{summary['test']} (p = {summary['p_value']}) and the default {default} "
        f"(p = {summary['default_p_value']}) disagree at {SIGNIFICANCE}; say so in the answer"
    )
    notes.append(note("default_disagrees", text, **params))


# Groups


def _groups(frame: pd.DataFrame, x: str, y: str) -> tuple[dict[Any, Values], list[Note]]:
    """The values of each group with 2 or more, highest mean first, and what was left out."""
    labels, values = pd.Series(frame[x]), _finite(frame, y)
    named = (labels.notna() & (labels.astype(str).str.strip() != "")).to_numpy(dtype=bool)
    valued = ~np.isnan(values)
    notes: list[Note] = []
    if missing := int((~named).sum()):
        text = f"{missing} rows have no {x}; left out"
        notes.append(note("missing_groups", text, count=missing, column=x))
    if lacking := int((named & ~valued).sum()):
        notes.append(
            note("rows_without_value", f"{lacking} rows lack a value; left out", count=lacking)
        )
    kept = pd.DataFrame({"group": labels, "value": values})[named & valued]
    found = {name: part.to_numpy(dtype=np.float64) for name, part in kept.groupby("group")["value"]}
    groups = {name: part for name, part in found.items() if len(part) > 1}
    single = len(found) - len(groups)
    if len(found) >= MIN_GROUPS and not groups:
        raise StatsError(
            f"every {x} has one row, so there is no spread to compare; return one row per order, "
            "customer, or day, not one per group"
        )
    if len(groups) < MIN_GROUPS:
        raise StatsError(
            f"a comparison needs at least {MIN_GROUPS} groups with 2 or more rows each; the query "
            f"has {len(groups)}"
        )
    if len(groups) > MAX_GROUPS:
        raise StatsError(
            f"{len(groups)} groups are too many; compare at most {MAX_GROUPS}, or choose a "
            f"coarser {x}"
        )
    if single:
        text = f"{single} groups have only one row; left out"
        notes.append(note("single_row_groups", text, count=single))
    return dict(sorted(groups.items(), key=lambda item: -float(item[1].mean()))), notes


def _group_test(test: str, groups: list[Values]) -> Outcome:
    from scipy import stats
    from statsmodels.stats.oneway import anova_oneway

    found: Any
    if test == "welch" and len(groups) == 2:
        found = stats.ttest_ind(groups[0], groups[1], equal_var=False)
    elif test == "welch":
        found = anova_oneway(groups, use_var="unequal")
    elif test == "brown_forsythe":
        found = anova_oneway(groups, use_var="bf")
    elif test == "student":
        found = stats.ttest_ind(groups[0], groups[1])
    elif test == "anova":
        found = stats.f_oneway(*groups)
    elif test == "mann_whitney":
        found = stats.mannwhitneyu(groups[0], groups[1])
    else:
        found = stats.kruskal(*groups)
    return float(found.statistic), float(found.pvalue)


def _welch_interval(high: Values, low: Values) -> tuple[float, float]:
    from scipy import stats

    found: Any = stats.ttest_ind(high, low, equal_var=False)
    interval = found.confidence_interval()
    return float(interval.low), float(interval.high)


def _means_size(names: list[Any], parts: list[Values]) -> dict[str, Any]:
    """How far apart the means are; parts are sorted, highest mean first."""
    high, low = float(parts[0].mean()), float(parts[-1].mean())
    size: dict[str, Any] = {
        "compares": "means",
        "highest": names[0],
        "lowest": names[-1],
        "difference": measured(high - low),
        "difference_percent": rounded(100 * (high - low) / low) if low > 0 else None,
    }
    if len(parts) == 2:
        start, end = _welch_interval(parts[0], parts[1])
        size |= {
            "ci_low": measured(start),
            "ci_high": measured(end),
            "confidence_percent": CONFIDENCE_PERCENT,
        }
    return size


def _ranks_size(names: list[Any], parts: list[Values], notes: list[Note]) -> dict[str, Any]:
    """Which groups tend to be higher, by mean rank, with their medians. A few very large values
    can give the other group the higher mean, so no difference of means is offered."""
    from scipy import stats

    ranks = stats.rankdata(np.concatenate(parts))
    split = np.split(ranks, np.cumsum([len(part) for part in parts])[:-1])
    means = [float(part.mean()) for part in split]
    top, bottom = means.index(max(means)), means.index(min(means))
    if top != 0:
        text = (
            f"{names[0]} has the highest average but {names[top]} tends to be higher; a few very "
            "large values can do this, so do not use the averages for the direction"
        )
        notes.append(note("means_differ", text, highest=names[0]))
    return {
        "compares": "ranks",
        "highest": names[top],
        "lowest": names[bottom],
        "highest_median": measured(float(np.median(parts[top]))),
        "lowest_median": measured(float(np.median(parts[bottom]))),
    }


def compare_groups(frame: pd.DataFrame, x: str, y: str, test: str | None = None) -> dict[str, Any]:
    """Whether y differs between the groups of x by more than chance: by its means, or by its ranks
    when the question names a rank test."""
    test = _choice(test, GROUP_TESTS)
    groups, notes = _groups(frame, x, y)
    parts = list(groups.values())
    if test in ("student", "mann_whitney") and len(parts) > 2:
        wider = "anova" if test == "student" else "kruskal"
        raise StatsError(f"{test} compares 2 groups and the query has {len(parts)}; use {wider}")
    constant = [bool(np.ptp(part) == 0) for part in parts]
    if all(constant):
        raise StatsError(f"no group varies in {y}, so there is no spread to compare")
    # Welch's ANOVA weighs each group by 1 / variance, so it has no result with a constant one.
    # Brown-Forsythe does not, and it also allows unequal spread: with a classical ANOVA, one tiny
    # constant group would make noise between the others look significant.
    default = "brown_forsythe" if len(parts) > 2 and any(constant) else "welch"
    chosen = default if test in (None, "welch") else str(test)
    if chosen == "brown_forsythe":
        text = "one group never varies, so Brown-Forsythe's ANOVA replaced Welch's"
        notes.append(note("welch_undefined", text))
    statistic, p_value = _group_test(chosen, parts)
    names = [cell(name) for name in groups]
    welch = "Welch's t-test, two-sided" if len(parts) == 2 else "Welch's ANOVA"
    summary: dict[str, Any] = {
        "method": GROUP_METHODS.get(chosen, f"{welch}, which does not assume equal spread"),
        "test": chosen,
        "statistic": rounded(statistic, 4),
        "significant": p_value < SIGNIFICANCE,
        "groups": len(parts),
        "rows": sum(len(part) for part in parts),
    }
    _add_p_values(summary, p_value)
    ranked = chosen in RANK_TESTS
    summary |= _ranks_size(names, parts, notes) if ranked else _means_size(names, parts)
    if chosen != default:
        _versus_default(summary, default, _group_test(default, parts)[1], p_value, notes)
    if small := sum(len(part) < SMALL_GROUP for part in parts):
        text = f"{small} groups have fewer than {SMALL_GROUP} rows, so the p-value is less reliable"
        notes.append(note("small_groups", text, count=small))
    rows = [
        [name, len(part), measured(float(part.mean())), measured(float(np.median(part))),
         measured(float(part.std(ddof=1)))]
        for name, part in zip(names, parts, strict=True)
    ]  # fmt: skip
    return {
        "kind": "compare_groups",
        "summary": summary,
        "table": table([x, "rows", "mean", "median", "std"], rows),
        "notes": notes,
    }


# One column


def _shape_test(test: str, values: Values) -> Outcome:
    import warnings

    from scipy import stats

    found: Any
    if test == "ks":
        # Standardized by hand: kstest(values, "norm", args=...) raises in scipy 1.18.1.
        found = stats.kstest((values - values.mean()) / values.std(ddof=1), "norm")
    elif test == "dagostino":
        found = stats.normaltest(values)
    else:
        with warnings.catch_warnings():
            # Above 5,000 values scipy warns about the p-value; the large_sample note says it.
            warnings.simplefilter("ignore", UserWarning)
            found = stats.shapiro(values)
    return float(found.statistic), float(found.pvalue)


def distribution(frame: pd.DataFrame, y: str, test: str | None = None) -> dict[str, Any]:
    """The centre, spread, and shape of y, and whether it could come from a normal distribution."""
    from scipy import stats

    test = _choice(test, SHAPE_TESTS)
    values = _finite(frame, y)
    lacking = int(np.isnan(values).sum())
    values = values[~np.isnan(values)]
    if len(values) < MIN_VALUES:
        raise StatsError(f"a distribution needs at least {MIN_VALUES} values; {len(values)} found")
    if np.ptp(values) == 0:
        raise StatsError(f"every {y} is the same value, so it has no distribution to describe")
    notes: list[Note] = []
    if lacking:
        notes.append(
            note("rows_without_value", f"{lacking} rows lack a value; left out", count=lacking)
        )
    chosen = test or SHAPE_TESTS[0]
    statistic, p_value = _shape_test(chosen, values)
    skewness = float(stats.skew(values))
    side = "right-skewed" if skewness > 0 else "left-skewed"
    p25, median, p75 = (float(q) for q in np.percentile(values, [25, 50, 75]))
    summary: dict[str, Any] = {
        "method": f"{SHAPE_METHODS[chosen]}; population skewness and excess kurtosis, both 0 for "
        "a normal distribution",
        "test": chosen,
        "statistic": rounded(statistic, 4),
        "normal": p_value >= SIGNIFICANCE,
        "shape": "symmetric" if abs(skewness) < SYMMETRIC else side,
        "rows": len(values),
        "mean": measured(float(values.mean())),
        "median": measured(median),
        "std": measured(float(values.std(ddof=1))),
        "min": measured(float(values.min())),
        "p25": measured(p25),
        "p75": measured(p75),
        "max": measured(float(values.max())),
        "skewness": rounded(skewness, 4),
        "kurtosis": rounded(float(stats.kurtosis(values)), 4),
    }
    _add_p_values(summary, p_value)
    if chosen != SHAPE_TESTS[0]:
        p_default = _shape_test(SHAPE_TESTS[0], values)[1]
        _versus_default(summary, SHAPE_TESTS[0], p_default, p_value, notes)
    if chosen == "ks":
        text = "the mean and spread come from the same values, so this p-value is too high"
        notes.append(note("ks_estimated", text))
    if chosen == "shapiro" and len(values) > SHAPIRO_ROWS:
        text = f"with {len(values)} values the p-value is approximate; look at the shape too"
        notes.append(note("large_sample", text, rows=len(values)))
    return {"kind": "distribution", "summary": summary, "table": None, "notes": notes}
