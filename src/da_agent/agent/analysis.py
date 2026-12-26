"""The analyze tool's contract: its spec, its arguments, and the checks the Worker runs before the
sandbox. See docs/adr/0051.

The model names a kind, one SELECT, and columns. Code reads the arguments, refuses what the method
cannot use (an average to split, five dimensions, a range that is not a date), and only then
starts a sandbox. The method itself is code in da_agent.storage.stats and change.
"""

import datetime as dt
import itertools
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol, cast, get_args

import sqlglot
from pydantic import ValidationError
from sqlglot import exp
from sqlglot.errors import ParseError

from da_agent.llm.types import ToolSpec
from da_agent.runner.runner import DateSpan, StatsKind, StatsResult, StatsTest

ANALYZE = "analyze"
ANALYZE_KINDS: tuple[str, ...] = get_args(StatsKind)
PLAN_ANALYSES = ("none", *ANALYZE_KINDS)
MAX_ANALYSES = 4
MAX_DIMENSIONS = 4
MAX_HORIZON = 12
MAX_BALANCE_DIMENSIONS = 2
MAX_AGES = 5
# The bounds StatsRun enforces, checked here so the model gets a message instead of a crash.
MAX_NAME_CHARS, MAX_AGE_DAYS = 200, 100_000

# The tests each kind offers, its default first. da_agent.storage.hypothesis runs them.
TESTS: dict[str, tuple[str, ...]] = {
    "compare_groups": ("welch", "student", "anova", "mann_whitney", "kruskal"),
    "distribution": ("shapiro", "ks", "dagostino"),
}
# What a small model writes when it means "you choose".
NO_TEST = ("", "auto", "default", "none")
# Common names of a test, after lower case and with every run of other characters as "_". A plain
# t-test is Welch's. Wilcoxon is left out: it can mean a paired test, which is not offered.
TEST_NAMES: dict[str, StatsTest] = {
    "t": "welch", "ttest": "welch", "welch_s_t": "welch", "welch_t": "welch", "welchs_t": "welch",
    "welch_anova": "welch", "welch_s_anova": "welch",
    "student_s_t": "student", "student_t": "student", "students_t": "student",
    "one_way_anova": "anova", "oneway_anova": "anova", "f": "anova",
    "mann_whitney_u": "mann_whitney", "mannwhitneyu": "mann_whitney",
    "kruskal_wallis": "kruskal", "kruskal_wallis_h": "kruskal",
    "shapiro_wilk": "shapiro", "kolmogorov_smirnov": "ks",
    "d_agostino": "dagostino", "d_agostino_pearson": "dagostino",
}  # fmt: skip

CHANGE_GUIDANCE = "These are where the change happened, not why it happened; say so in the answer."
# What the result cannot say by itself, sent with it.
GUIDANCE: dict[str, str] = {
    "explain_change": CHANGE_GUIDANCE,
    "compare_groups": (
        "Give the size of the difference before the p-value. Significant means the difference is "
        "unlikely to be chance, not that it is large, and not why it is there. Not significant "
        "means the data does not show a difference, not that the groups are equal. When compares "
        "is 'ranks', say which group tends to be higher and give the medians, not the averages. "
        "A p_value of 0.0 means below 0.0001."
    ),
    "distribution": (
        "normal is false when the test rejects a normal distribution at 0.05. In a large sample "
        "even a small departure is rejected, so describe the shape and skewness too. normal true "
        "means only that the data does not rule it out. A p_value of 0.0 means below 0.0001."
    ),
}

_RANGE = {
    "type": "object",
    "properties": {"start": {"type": "string"}, "end": {"type": "string"}},
}

ANALYZE_SPEC = ToolSpec(
    name=ANALYZE,
    description=(
        "Run a fixed analysis on one query's result. Code picks the method and reads every row "
        "the query returns, so aggregate to the level you want first "
        "(except for compare_groups and distribution). Kinds: "
        "'explain_change': where did a sum or count change between two periods? x is a date, y "
        "a SUM or COUNT, and dimensions are 1 to 4 columns that could explain the change, such "
        "as branch, channel, or category. before and after are date ranges from the periods "
        "given with the question; group x by day to compare part of a month. "
        "'trend': is y rising or falling? x is one date per period, for example "
        "date_trunc('month', order_date). 'forecast': the next periods of y with a 95% "
        "interval; x as for trend. 'correlation': do two numeric columns x and y move "
        "together? 'outliers': which rows have an unusual y? x labels each row, such as a day. "
        "'balance': what remains at the end of a day, such as debt still owed or stock on hand: "
        "one row per movement, x its date, y its amount signed + when it raises the balance and "
        "- when it lowers it, and as_of the day. "
        "'compare_groups': is the difference in y between groups real or chance? x is the group; "
        "return one row per thing compared, such as an order, not averages. 'distribution': the "
        "shape of y: skewness, kurtosis, and whether it is normal; one row per value. "
        "Unfinished first or last periods are left out for you. Answer with the numbers it "
        "returns."
    ),
    parameters={
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": list(ANALYZE_KINDS)},
            "sql": {
                "type": "string",
                "description": "One SELECT that returns x, y, and any dimensions.",
            },
            "x": {"type": "string", "description": "The column of dates, labels, or values."},
            "y": {"type": "string", "description": "The numeric column to analyse."},
            "dimensions": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": MAX_DIMENSIONS,
                "description": (
                    "explain_change: columns of the query to split by. balance: first the item "
                    "each movement belongs to (an order, a product, a batch), then optionally the "
                    "group items add up to (a customer)."
                ),
            },
            "before": {
                **_RANGE,
                "description": (
                    "explain_change only: the earlier range, ISO dates, both ends included."
                ),
            },
            "after": {**_RANGE, "description": "explain_change only: the later range."},
            "periods": {
                "type": "integer",
                "description": f"forecast only: how many periods ahead, 1 to {MAX_HORIZON}.",
            },
            "as_of": {
                "type": "string",
                "description": "balance only: the ISO day whose end the balance is taken at.",
            },
            "opened": {
                "type": "string",
                "description": (
                    "balance only: the column of the date each item started, such as the order "
                    "date, to give each open item its age."
                ),
            },
            "ages": {
                "type": "array",
                "items": {"type": "integer"},
                "maxItems": MAX_AGES,
                "description": (
                    "balance only: increasing upper limits of the age groups in days, such as "
                    "[7, 15] for 0-7, 8-15, and over 15; needs opened."
                ),
            },
            "test": {
                "type": "string",
                "enum": list(get_args(StatsTest)),
                "description": (
                    "compare_groups and distribution only, and only when the question names a "
                    "test. compare_groups: student, "
                    "anova (a one-way ANOVA), mann_whitney, "
                    "kruskal; distribution: ks (Kolmogorov-Smirnov), dagostino. Otherwise leave "
                    "it out: the default is welch, which is also any t-test "
                    "without more detail, or shapiro for distribution."
                ),
            },
        },
        "required": ["kind", "sql", "x", "y"],
    },
)

# Added only when analyze is offered, so runs without it keep their prompt.
ANALYSIS_GUIDE = (
    "When to use analyze: to explain where a total changed between two periods "
    "(explain_change), for a trend or growth, a forecast, a correlation, or outliers, call "
    "analyze and answer with its numbers. For what remains at the end of a day (debt still "
    "owed, stock on hand, a batch left), call analyze with kind 'balance'. "
    "For whether a difference between groups is real or could be chance, use 'compare_groups'; "
    "for the shape of a column, 'distribution'. Which group is higher, without asking whether it "
    "is real, is a ranking for run_sql. "
    "Do not judge these by reading rows through run_sql: "
    "its results are cut to a few dozen rows. For a single total, count, or ranking, run_sql "
    "is enough."
)

CHANGE_DIRECTIVE = (
    "This question needs an explain_change analysis: call analyze with kind 'explain_change', "
    "a query that returns one row per day and segment with a SUM or COUNT as y, the columns "
    "that could explain the change as dimensions, and before and after ranges from the periods "
    "above. Answer with the numbers it returns, and say that they show where the change "
    "happened, not why. Do not compute it in run_sql. If analyze refuses y because it is not "
    "a sum or a count, such as an average, answer with run_sql instead."
)
KIND_DIRECTIVE = (
    "This question needs a {kind} analysis: call analyze with kind '{kind}' and a query that "
    "returns one row per period or item, then answer with the numbers it returns. Do not "
    "compute it in run_sql."
)


BALANCE_DIRECTIVE = (
    "This question asks what remains at the end of a day, such as debt still owed, stock on "
    "hand, or a batch left: call analyze with kind 'balance' and one query that returns one row "
    "per movement. x is its date; y is its amount, + when it raises the balance (an order's "
    "total, goods received) and - when it lowers it (a payment, goods sold); the first "
    "dimension is the item each movement belongs to (an order, a product, a batch); the second, "
    "when the question adds items up by one, is the group (a customer); as_of is the day. Put "
    "increases and decreases in one query with UNION ALL, and leave out the movements the "
    "documents exclude. For the age of a debt, give opened, the column of each item's start "
    "date, and ages. Answer with the numbers it returns; do arithmetic on them with run_sql if "
    "needed."
)


COMPARE_DIRECTIVE = (
    "This question asks whether groups really differ: call analyze with kind 'compare_groups' "
    "and a query that returns one row per thing compared (an order, a customer, a day), with x "
    "its group and y its number. Do not average in the query. When the question names a test, "
    "give that one as test: 'one-way ANOVA' is anova, 'Mann-Whitney' is mann_whitney, "
    "'Kruskal-Wallis' is kruskal, 'Student' is student. Otherwise leave test out. "
    "Answer with the numbers it returns, the size of the difference first. Do not compute a test "
    "in run_sql."
)
DISTRIBUTION_DIRECTIVE = (
    "This question asks about the shape of a column: call analyze with kind 'distribution' and a "
    "query that returns y, one row per value. Give test only when the question names one. Answer "
    "with the numbers it returns. Do not compute a test in run_sql: the database has no test "
    "functions."
)


class AnalyzeArgumentError(ValueError):
    """The analyze arguments are unusable. The message tells the model how to fix them."""


@dataclass(frozen=True)
class AnalyzeRequest:
    kind: StatsKind
    sql: str
    x: str
    y: str
    dimensions: tuple[str, ...] = ()
    before: DateSpan | None = None
    after: DateSpan | None = None
    periods: int = 1
    as_of: dt.date | None = None
    opened: str | None = None
    ages: tuple[int, ...] = ()
    test: StatsTest | None = None


class StatsDataset(Protocol):
    """A dataset that can run fixed analyses, such as SandboxDataset."""

    def stats(
        self,
        kind: StatsKind,
        sql: str,
        x: str,
        y: str,
        *,
        dimensions: tuple[str, ...] | list[str] = (),
        before: DateSpan | None = None,
        after: DateSpan | None = None,
        periods: int = 1,
        as_of: dt.date | None = None,
        opened: str | None = None,
        ages: Sequence[int] = (),
        test: StatsTest | None = None,
    ) -> StatsResult: ...


def can_stats(dataset: object) -> bool:
    """Whether the dataset runs fixed analyses: SandboxDataset does, SqliteDataset does not."""
    return callable(getattr(dataset, "stats", None))


def _span(value: Any, name: str) -> DateSpan:
    if not isinstance(value, dict):
        raise AnalyzeArgumentError(
            f'{name} must be a range such as {{"start": "2026-09-01", "end": "2026-09-30"}}'
        )
    try:
        start = dt.date.fromisoformat(str(value.get("start")))
        end = dt.date.fromisoformat(str(value.get("end")))
        return DateSpan(start=start, end=end)
    except (ValueError, ValidationError) as error:
        raise AnalyzeArgumentError(
            f"{name} needs ISO dates with start on or before end, such as 2026-09-01"
        ) from error


def parse_analyze(arguments: dict[str, Any]) -> AnalyzeRequest:
    """Read analyze arguments, or raise AnalyzeArgumentError."""
    kind = arguments.get("kind")
    if kind not in ANALYZE_KINDS:
        raise AnalyzeArgumentError(f"kind must be one of {list(ANALYZE_KINDS)}")
    sql, x, y = arguments.get("sql"), arguments.get("x"), arguments.get("y")
    if kind == "distribution":
        x = y  # A distribution has no x, whatever the model wrote there.
    if not all(isinstance(value, str) and value.strip() for value in (sql, x, y)):
        raise AnalyzeArgumentError("sql, x, and y are required strings")
    periods = arguments.get("periods", 1)
    if isinstance(periods, bool) or not isinstance(periods, int) or not 1 <= periods <= MAX_HORIZON:
        raise AnalyzeArgumentError(f"periods must be a whole number from 1 to {MAX_HORIZON}")
    test = _parse_test(kind, arguments.get("test"))
    request = AnalyzeRequest(
        kind=kind, sql=str(sql), x=str(x), y=str(y), periods=periods, test=test
    )
    if kind == "balance":
        return _parse_balance(request, arguments)
    if kind != "explain_change":
        return request
    dimensions = arguments.get("dimensions")
    if (
        not isinstance(dimensions, list)
        or not 1 <= len(dimensions) <= MAX_DIMENSIONS
        or not all(isinstance(name, str) and name.strip() for name in dimensions)
    ):
        raise AnalyzeArgumentError(
            f"dimensions must list 1 to {MAX_DIMENSIONS} columns of the query to split by"
        )
    return AnalyzeRequest(
        kind=kind,
        sql=str(sql),
        x=str(x),
        y=str(y),
        dimensions=tuple(dimensions),
        before=_span(arguments.get("before"), "before"),
        after=_span(arguments.get("after"), "after"),
        periods=periods,
    )


def _parse_test(kind: str, value: Any) -> StatsTest | None:
    """The test the question names, or None for the kind's default."""
    if value is None or (isinstance(value, str) and value.strip().lower() in NO_TEST):
        return None
    if kind not in TESTS:
        raise AnalyzeArgumentError(f"test is only for {' and '.join(TESTS)}; leave it out")
    name = re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_")
    name = name.removesuffix("_test")
    name = TEST_NAMES.get(name, name)
    if name not in TESTS[kind]:
        raise AnalyzeArgumentError(
            f"for {kind}, test must be one of {list(TESTS[kind])}, or left out"
        )
    return cast(StatsTest, name)


def _parse_balance(request: AnalyzeRequest, arguments: dict[str, Any]) -> AnalyzeRequest:
    try:
        as_of = dt.date.fromisoformat(str(arguments.get("as_of")))
    except ValueError as error:
        raise AnalyzeArgumentError(
            "balance needs as_of, the ISO day whose end the balance is taken at, such as 2025-11-12"
        ) from error
    dimensions = arguments.get("dimensions", [])
    if (
        not isinstance(dimensions, list)
        or len(dimensions) > MAX_BALANCE_DIMENSIONS
        or not all(isinstance(name, str) and name.strip() for name in dimensions)
    ):
        raise AnalyzeArgumentError(
            "for balance, dimensions lists at most 2 columns: the item each movement belongs to, "
            "then optionally the group items add up to"
        )
    opened, ages = arguments.get("opened"), arguments.get("ages", [])
    if opened is not None and not (
        isinstance(opened, str) and opened.strip() and len(opened) <= MAX_NAME_CHARS
    ):
        raise AnalyzeArgumentError("opened must be the name of a column of the query")
    if opened and not dimensions:
        raise AnalyzeArgumentError(
            "opened needs an item: give the item each movement belongs to as the first dimension"
        )
    if not isinstance(ages, list) or not all(
        isinstance(limit, int) and not isinstance(limit, bool) and 0 <= limit <= MAX_AGE_DAYS
        for limit in ages
    ):
        raise AnalyzeArgumentError("ages must list whole numbers of days, such as [7, 15]")
    if len(ages) > MAX_AGES:
        raise AnalyzeArgumentError(f"ages lists at most {MAX_AGES} limits")
    if any(later <= earlier for earlier, later in itertools.pairwise(ages)):
        raise AnalyzeArgumentError("ages must be increasing, such as [7, 15]")
    if ages and not opened:
        raise AnalyzeArgumentError("ages needs opened, the column of each item's start date")
    return AnalyzeRequest(
        kind=request.kind,
        sql=request.sql,
        x=request.x,
        y=request.y,
        dimensions=tuple(dimensions),
        as_of=as_of,
        opened=opened or None,
        ages=tuple(ages),
    )


def request_json(request: AnalyzeRequest) -> dict[str, Any]:
    """The arguments as code read them, with ISO dates. The SQL travels separately."""

    def shown(span: DateSpan | None) -> dict[str, str] | None:
        return (
            None if span is None else {"start": span.start.isoformat(), "end": span.end.isoformat()}
        )

    return {
        "x": request.x,
        "y": request.y,
        "dimensions": list(request.dimensions),
        "before": shown(request.before),
        "after": shown(request.after),
        "periods": request.periods,
        "as_of": request.as_of.isoformat() if request.as_of else None,
        "opened": request.opened,
        "ages": list(request.ages),
        "test": request.test,
    }


_WRAPPERS = (exp.Alias, exp.Cast, exp.TryCast, exp.Coalesce, exp.Paren)


def _unwrapped(value: exp.Expr) -> exp.Expr:
    while isinstance(value, _WRAPPERS) and isinstance(value.this, exp.Expr):
        value = value.this
    return value


def _sources(tree: exp.Expr, select: exp.Select) -> list[tuple[str, exp.Select]]:
    """The CTEs and subqueries a SELECT reads from, by the name the SELECT gives them."""
    ctes = {cte.alias_or_name: cte.this for cte in tree.find_all(exp.CTE)}
    found = []
    from_ = select.args.get("from_")
    for source in [
        from_.this if from_ else None,
        *(j.this for j in select.args.get("joins") or []),
    ]:
        if isinstance(source, exp.Subquery) and isinstance(source.this, exp.Select):
            found.append((source.alias_or_name, source.this))
        elif isinstance(source, exp.Table) and isinstance(ctes.get(source.name), exp.Select):
            found.append((source.alias_or_name, ctes[source.name]))
    return found


def _definition(tree: exp.Expr, select: exp.Select, name: str, depth: int = 0) -> exp.Expr | None:
    """The expression a column of the SELECT stands for, followed into the CTE or subquery it
    comes from, so an average computed inside one is still an average."""
    found = next((p for p in select.expressions if p.alias_or_name == name), None)
    if found is None:
        return None
    value = _unwrapped(found)
    if depth < 5 and isinstance(value, exp.Column):
        sources = _sources(tree, select)
        if value.table:
            sources = [s for s in sources if s[0] == value.table]
        for _, inner in sources:
            deeper = _definition(tree, inner, value.name, depth + 1)
            if deeper is not None:
                return deeper
    return value


def additive_problem(sql: str, y: str, dialect: str = "duckdb") -> str | None:
    """Why y cannot be split into parts that add up to its change, or None when it can: a SUM, a
    COUNT without DISTINCT, or a value with no aggregate that code sums. y is followed into CTEs
    and subqueries. A query that does not parse, or has no column y, is left to the sandbox,
    which names the problem."""
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except ParseError:
        return None
    select = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
    if select is None:
        return None
    value = _definition(tree, select, y)
    if value is None:
        return None
    if not any(True for _ in value.find_all(exp.AggFunc)):
        return None
    distinct = value.find(exp.Distinct) is not None
    if isinstance(value, (exp.Sum, exp.Count)) and not distinct:
        return None
    return (
        f"explain_change splits sums and counts, and y is {value.sql(dialect)} here; use SUM or "
        "COUNT, or answer this one with run_sql"
    )


def analysis_directive(kind: str) -> str:
    """What the tool loop is told when the plan names an analysis; nothing for "none"."""
    if kind == "explain_change":
        return CHANGE_DIRECTIVE
    if kind == "balance":
        return BALANCE_DIRECTIVE
    if kind == "compare_groups":
        return COMPARE_DIRECTIVE
    if kind == "distribution":
        return DISTRIBUTION_DIRECTIVE
    if kind in ANALYZE_KINDS:
        return KIND_DIRECTIVE.format(kind=kind)
    return ""
