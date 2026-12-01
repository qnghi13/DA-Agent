"""Insight cards: what stands out in a dataset, computed as soon as its build is installed.

See docs/design/2026-12-01-insight-cards.md. A model named the roles once (the table, its date,
the measure, the columns to split by, and the status groups that count). Code here writes the SQL
from those names, runs the fixed analyses of ADR 0051 in the sandbox, keeps the findings that are
clear enough, and ranks them. Every number on a card comes from an analysis; no model writes one.
"""

import calendar
import datetime as dt
import logging
from typing import Any

from sqlglot import exp

from da_agent.agent.analysis import StatsDataset
from da_agent.ingestion.build import BuildReport
from da_agent.ingestion.insight_roles import _group_columns
from da_agent.ingestion.spec import DatasetSpec, InsightRoles
from da_agent.runner.runner import DateSpan, SandboxRunner, StatsResult
from da_agent.storage.sandbox_dataset import SandboxDataset
from da_agent.storage.sqlite_dataset import QueryError

logger = logging.getLogger(__name__)

MAX_CARDS = 3
MIN_CHANGE_PERCENT = 10.0
TREND_MONTHS, MIN_TREND_MONTHS = 12, 6
OUTLIER_DAYS, MIN_OUTLIER_DAYS, MAX_OUTLIERS = 365, 30, 5
# A card names only days far outside the usual: the analysis flags |z| above 3.5, which a
# seasonal month reaches (3.5 to 5 on the synthetic shop's Decembers); a real spike scored 20.
CARD_Z = 6.0
TREND_SCORE, OUTLIER_SCORE = 50.0, 30.0
CARD_TABLE_ROWS = 10
# Clean column names start with a letter (IDENTIFIER_PATTERN), so these aliases never meet one.
DAY, PERIOD, VALUE = "_day", "_period", "_value"


def _name(identifier: str) -> str:
    return exp.to_identifier(identifier, quoted=True).sql("duckdb")


def _day(column: str) -> str:
    return f"CAST({_name(column)} AS DATE)"


def _where(roles: InsightRoles, group_column: str | None, *more: str) -> str:
    conditions = list(more)
    if roles.counted and group_column:
        labels = ", ".join(exp.Literal.string(label).sql("duckdb") for label in roles.counted)
        conditions.insert(0, f"{_name(group_column)} IN ({labels})")
    return f" WHERE {' AND '.join(conditions)}" if conditions else ""


def base_sql(roles: InsightRoles, group_column: str | None, *conditions: str) -> str:
    """One row per day and segment with the summed measure, over the rows that count."""
    dimensions = "".join(f", {_name(name)}" for name in roles.dimensions)
    # Names are quoted by sqlglot and checked against the build; values are fixed labels.
    return (
        f"SELECT {_day(roles.date)} AS {DAY}{dimensions}, "  # noqa: S608
        f"SUM({_name(roles.measure.column)}) AS {VALUE} FROM {_name(roles.table)}"
        f"{_where(roles, group_column, *conditions)} GROUP BY ALL"
    )


def _series_sql(roles: InsightRoles, group_column: str | None, grain: str, since: dt.date) -> str:
    period = f"date_trunc('{grain}', {_day(roles.date)})" if grain != "day" else _day(roles.date)
    after = f"{_day(roles.date)} >= DATE '{since.isoformat()}'"
    return (
        f"SELECT CAST({period} AS DATE) AS {PERIOD}, "  # noqa: S608
        f"SUM({_name(roles.measure.column)}) AS {VALUE} "
        f"FROM {_name(roles.table)}{_where(roles, group_column, after)} GROUP BY 1 ORDER BY 1"
    )


def whole_months(start: dt.date, end: dt.date) -> list[tuple[dt.date, dt.date]]:
    """The calendar months the data covers from their first to their last day."""
    months = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        first = dt.date(year, month, 1)
        last = dt.date(year, month, calendar.monthrange(year, month)[1])
        if first >= start and last <= end:
            months.append((first, last))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def _coverage(report: BuildReport, roles: InsightRoles) -> tuple[dt.date, dt.date] | None:
    table = next((t for t in report.tables if t.name == roles.table), None)
    column = next((c for c in table.columns if c.name == roles.date), None) if table else None
    if column is None or not column.min_value or not column.max_value:
        return None
    try:
        return (
            dt.date.fromisoformat(column.min_value[:10]),
            dt.date.fromisoformat(column.max_value[:10]),
        )
    except ValueError:
        return None


def _card(kind: str, roles: InsightRoles, sql: str, result: StatsResult, **arguments: Any) -> dict:
    table = result.table or {}
    rows = list(table.get("rows") or [])
    return {
        "kind": kind,
        "sql": sql,
        "arguments": {"y": roles.measure.label, **arguments},
        "summary": result.summary,
        "notes": result.notes,
        "table": {
            "columns": table.get("columns") or [],
            "rows": rows[:CARD_TABLE_ROWS],
            "truncated": bool(table.get("truncated")) or len(rows) > CARD_TABLE_ROWS,
        },
    }


def _run(
    dataset: StatsDataset, kind: str, sql: str, x: str, skipped: list[dict], **options: Any
) -> StatsResult | None:
    try:
        result = dataset.stats(kind, sql, x, VALUE, **options)  # type: ignore[arg-type]
    except QueryError as error:
        skipped.append({"kind": kind, "reason": str(error)[:200]})
        return None
    if result.status != "ok":
        skipped.append({"kind": kind, "reason": (result.error or result.status)[:200]})
        return None
    return result


def _change_card(
    roles: InsightRoles, sql: str, result: StatsResult, spans: dict[str, DateSpan]
) -> tuple[tuple[float, dict] | None, str]:
    """A change card when both months have a total above zero and it moved enough."""
    summary = result.summary
    totals = [(summary.get(side) or {}).get("total") for side in ("before", "after")]
    if not all(isinstance(total, (int, float)) and total > 0 for total in totals):
        return None, "a month's total is not above zero"
    percent = summary.get("change_percent")
    if not isinstance(percent, (int, float)) or abs(percent) < MIN_CHANGE_PERCENT:
        return None, f"a change of {percent}% is under {MIN_CHANGE_PERCENT}%"
    arguments = {"x": DAY, "dimensions": list(roles.dimensions),
                 **{k: v.model_dump(mode="json") for k, v in spans.items()}}  # fmt: skip
    return (abs(percent), _card("explain_change", roles, sql, result, **arguments)), ""


def _strong_days(result: StatsResult) -> list[list[Any]]:
    """The rows of an outliers table whose robust z is at least CARD_Z either way."""
    table = result.table or {}
    columns = list(table.get("columns") or [])
    if "robust_z" not in columns:
        return []
    at = columns.index("robust_z")
    return [
        row
        for row in table.get("rows") or []
        if isinstance(row[at], (int, float)) and abs(row[at]) >= CARD_Z
    ]


def compute_cards(dataset: StatsDataset, roles: InsightRoles, report: BuildReport) -> dict:
    """Up to MAX_CARDS cards, best first, with the findings left out and why."""
    table = next((t for t in report.tables if t.name == roles.table), None)
    covered = _coverage(report, roles)
    if table is None or covered is None:
        return {"cards": [], "reason": "the roles name no dated table of this build"}
    groups = _group_columns(table)
    group_column = roles.group_column if roles.counted else None
    if roles.counted and group_column not in groups:
        return {"cards": [], "reason": "the counted groups name no group column of this build"}
    start, end = covered
    months = whole_months(start, end)
    found: list[tuple[float, dict]] = []
    skipped: list[dict] = []

    if len(months) >= 2 and roles.dimensions:
        before, after = months[-2], months[-1]
        between = (
            f"{_day(roles.date)} BETWEEN DATE '{before[0].isoformat()}' "
            f"AND DATE '{after[1].isoformat()}'"
        )
        sql = base_sql(roles, group_column, between)
        spans = {"before": DateSpan(start=before[0], end=before[1]),
                 "after": DateSpan(start=after[0], end=after[1])}  # fmt: skip
        result = _run(
            dataset, "explain_change", sql, DAY, skipped,
            dimensions=list(roles.dimensions), **spans,
        )  # fmt: skip
        if result is not None:
            card, reason = _change_card(roles, sql, result, spans)
            if card is not None:
                found.append(card)
            else:
                skipped.append({"kind": "explain_change", "reason": reason})
    else:
        skipped.append({"kind": "explain_change", "reason": "needs two whole months and a split"})

    recent = months[-TREND_MONTHS:]
    if len(recent) >= MIN_TREND_MONTHS:
        sql = _series_sql(roles, group_column, "month", recent[0][0])
        result = _run(dataset, "trend", sql, PERIOD, skipped)
        if result and result.summary.get("direction") in ("increasing", "decreasing"):
            found.append((TREND_SCORE, _card("trend", roles, sql, result, x=PERIOD)))
        elif result:
            skipped.append({"kind": "trend", "reason": "no clear direction"})
    else:
        skipped.append({"kind": "trend", "reason": f"needs {MIN_TREND_MONTHS} whole months"})

    since = max(start, end - dt.timedelta(days=OUTLIER_DAYS - 1))
    if (end - since).days + 1 >= MIN_OUTLIER_DAYS:
        sql = _series_sql(roles, group_column, "day", since)
        result = _run(dataset, "outliers", sql, PERIOD, skipped)
        strong = _strong_days(result) if result else []
        if result and 1 <= len(strong) <= MAX_OUTLIERS:
            kept = result.model_copy(
                update={
                    "summary": {**result.summary, "outliers": len(strong), "card_z": CARD_Z},
                    "table": {**(result.table or {}), "rows": strong, "truncated": False},
                }
            )
            card = _card("outliers", roles, sql, kept, x=PERIOD)
            found.append((OUTLIER_SCORE + len(strong), card))
        elif result:
            skipped.append(
                {"kind": "outliers", "reason": f"{len(strong)} days with |z| >= {CARD_Z}"}
            )
    else:
        skipped.append({"kind": "outliers", "reason": f"needs {MIN_OUTLIER_DAYS} days"})

    found.sort(key=lambda pair: -pair[0])
    return {
        "cards": [card for _, card in found[:MAX_CARDS]],
        "roles": roles.model_dump(mode="json"),
        "skipped": skipped,
    }


def insights_summary(
    runner: SandboxRunner, dataset_id: str, spec: DatasetSpec, report: BuildReport
) -> dict[str, Any]:
    """The cards of an installed build for its summary. Never raises: no cards is the outcome."""
    roles = spec.insight_roles
    if roles is None:
        return {"cards": [], "reason": "no roles"}
    try:
        return compute_cards(SandboxDataset(runner, dataset_id, report), roles, report)
    except Exception as error:  # Cards are optional; a failure must never fail the dataset.
        logger.warning("insight cards failed for %s: %s", dataset_id, type(error).__name__)
        return {"cards": [], "reason": f"failed: {type(error).__name__}"}
