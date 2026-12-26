"""The analyze tool (ADR 0051): arguments checked by code, additivity read from the SQL, and the
result returned in a shape the model and verification can both read."""

import datetime as dt
import json
from typing import Any, get_args

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from da_agent.agent.analysis import (
    ANALYZE,
    ANALYZE_KINDS,
    CHANGE_GUIDANCE,
    KIND_DIRECTIVE,
    TESTS,
    AnalyzeArgumentError,
    additive_problem,
    analysis_directive,
    parse_analyze,
)
from da_agent.agent.deep_plan import SYSTEM_PROMPT as DEEP_PLAN_PROMPT
from da_agent.agent.planning import ANALYSIS_FIELD
from da_agent.agent.tools import execute_tool, tool_specs
from da_agent.llm.types import ToolCall
from da_agent.runner.runner import DateSpan, StatsResult, StatsTest
from da_agent.storage.hypothesis import GROUP_TESTS, SHAPE_TESTS
from da_agent.storage.sqlite_dataset import QueryError, QueryResult, TableInfo

CHANGE_SQL = "SELECT day, branch, SUM(amount) AS revenue FROM orders GROUP BY ALL"
CHANGE = {
    "kind": "explain_change",
    "sql": CHANGE_SQL,
    "x": "day",
    "y": "revenue",
    "dimensions": ["branch"],
    "before": {"start": "2026-09-01", "end": "2026-09-30"},
    "after": {"start": "2026-10-01", "end": "2026-10-31"},
}
RESULT = StatsResult(
    status="ok",
    kind="explain_change",
    summary={"change": -1350.0, "top": {"dimension": "branch", "segment": "Q1"}},
    table={"columns": ["dimension", "segment"], "rows": [["(total)", "(all)"]], "truncated": False},
    notes=[],
    duration_seconds=1.5,
)


class FakeStatsDataset:
    dialect = "DuckDB"

    def __init__(self, result: StatsResult | BaseException = RESULT) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    def describe(self) -> list[TableInfo]:
        return []

    def query(self, sql: str) -> QueryResult:
        return QueryResult(["n"], [[1]], False)

    def stats(
        self,
        kind,
        sql,
        x,
        y,
        *,
        dimensions=(),
        before=None,
        after=None,
        periods=1,
        as_of=None,
        opened=None,
        ages=(),
        test=None,
    ):
        self.calls.append({"kind": kind, "sql": sql, "x": x, "y": y, "dimensions": list(dimensions),
                           "before": before, "after": after, "periods": periods,
                           "as_of": as_of, "opened": opened, "ages": list(ages),
                           "test": test})  # fmt: skip
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


def analyze(arguments: dict[str, Any], dataset=None, analyses_left: int | None = 4):
    call = ToolCall(id="c1", name=ANALYZE, arguments=arguments)
    return execute_tool(call, dataset or FakeStatsDataset(), analyses_left=analyses_left)


def test_analyze_is_offered_only_when_asked() -> None:
    plain = [spec.name for spec in tool_specs(None, "DuckDB")]
    asked = [spec.name for spec in tool_specs(None, "DuckDB", analysis=True)]

    assert ANALYZE not in plain
    assert asked == [*plain, ANALYZE]


def test_parse_analyze_reads_ranges_and_dimensions() -> None:
    request = parse_analyze(CHANGE)

    assert request.kind == "explain_change" and request.dimensions == ("branch",)
    assert request.before == DateSpan(start=dt.date(2026, 9, 1), end=dt.date(2026, 9, 30))
    assert request.after is not None and request.after.end == dt.date(2026, 10, 31)


@pytest.mark.parametrize(
    "change",
    [
        {"kind": "regression"},
        {"sql": 5},
        {"before": None},
        {"before": {"start": "1/9/2026", "end": "2026-09-30"}},
        {"before": {"start": "2026-09-30", "end": "2026-09-01"}},
        {"dimensions": []},
        {"dimensions": ["a", "b", "c", "d", "e"]},
        {"dimensions": "branch"},
    ],
)
def test_bad_explain_change_arguments_are_refused(change: dict[str, Any]) -> None:
    with pytest.raises(AnalyzeArgumentError):
        parse_analyze(CHANGE | change)


@pytest.mark.parametrize("periods", [0, 13, True, "3"])
def test_forecast_periods_are_bounded(periods: Any) -> None:
    arguments = {"kind": "forecast", "sql": "SELECT 1", "x": "m", "y": "v", "periods": periods}
    with pytest.raises(AnalyzeArgumentError, match="periods"):
        parse_analyze(arguments)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT day, SUM(amount) AS revenue FROM orders GROUP BY ALL",
        "SELECT day, COUNT(*) AS revenue FROM orders GROUP BY ALL",
        "SELECT day, quantity * price AS revenue FROM orders GROUP BY ALL",
        "SELECT day, CAST(SUM(amount) AS DOUBLE) AS revenue FROM orders GROUP BY ALL",
        "SELECT day, COALESCE(SUM(amount), 0) AS revenue FROM orders GROUP BY ALL",
        "SELECT day, amount AS revenue FROM orders GROUP BY ALL",
    ],
)
def test_sums_counts_and_plain_columns_are_additive(sql: str) -> None:
    assert additive_problem(sql, "revenue") is None


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT day, AVG(amount) AS revenue FROM orders GROUP BY ALL",
        "SELECT day, COUNT(DISTINCT order_id) AS revenue FROM orders GROUP BY ALL",
        "SELECT day, SUM(amount) / COUNT(*) AS revenue FROM orders GROUP BY ALL",
        "SELECT day, MAX(amount) AS revenue FROM orders GROUP BY ALL",
    ],
)
def test_averages_ratios_and_distinct_counts_are_not(sql: str) -> None:
    problem = additive_problem(sql, "revenue")

    assert problem is not None and "sums and counts" in problem


def test_a_successful_explain_change_returns_its_result_and_guidance() -> None:
    dataset = FakeStatsDataset()

    content, step = analyze(CHANGE, dataset)

    payload = json.loads(content)
    assert payload["kind"] == "explain_change"
    assert payload["arguments"]["before"] == {"start": "2026-09-01", "end": "2026-09-30"}
    assert payload["summary"] == RESULT.summary and payload["table"] == RESULT.table
    assert payload["notes"] == [] and payload["guidance"] == CHANGE_GUIDANCE
    assert (step.tool, step.ok, step.sql, step.row_count) == (ANALYZE, True, CHANGE_SQL, 1)
    assert dataset.calls[0]["dimensions"] == ["branch"]


def test_other_kinds_get_no_guidance() -> None:
    trend = StatsResult(status="ok", kind="trend", summary={"direction": "increasing"})
    arguments = {"kind": "trend", "sql": "SELECT m, v FROM t", "x": "m", "y": "v"}

    content, step = analyze(arguments, FakeStatsDataset(trend))

    assert "guidance" not in json.loads(content) and step.row_count == 1


def test_the_fifth_analysis_is_refused() -> None:
    dataset = FakeStatsDataset()

    _, step = analyze(CHANGE, dataset, analyses_left=0)

    assert (step.ok, step.error_kind) == (False, "analysis")
    assert dataset.calls == []


def test_a_not_additive_y_never_reaches_the_sandbox() -> None:
    dataset = FakeStatsDataset()
    sql = "SELECT day, branch, AVG(amount) AS revenue FROM orders GROUP BY ALL"

    content, step = analyze(CHANGE | {"sql": sql}, dataset)

    assert (step.ok, step.error_kind, step.sql) == (False, "analysis", sql)
    assert "sums and counts" in json.loads(content)["error"]
    assert dataset.calls == []


def test_a_bad_argument_is_an_arguments_error() -> None:
    _, step = analyze(CHANGE | {"dimensions": []})

    assert (step.ok, step.error_kind) == (False, "arguments")


def test_a_query_error_keeps_its_kind() -> None:
    dataset = FakeStatsDataset(QueryError("no rows between 2026-10-01 and 2026-10-31", "analysis"))

    content, step = analyze(CHANGE, dataset)

    assert (step.ok, step.error_kind) == (False, "analysis")
    assert "no rows between" in json.loads(content)["error"]


def test_analyze_unknown_without_the_offer() -> None:
    _, step = analyze(CHANGE, analyses_left=None)

    assert step.error_kind == "unknown_tool"


def test_a_crash_keeps_the_sql() -> None:
    _, step = analyze(CHANGE, FakeStatsDataset(RuntimeError("sandbox lost")))

    assert (step.error_kind, step.sql) == ("crash", CHANGE_SQL)


def test_analyze_records_its_kind_and_time_on_the_span() -> None:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")

    with tracer.start_as_current_span("tool.analyze"):
        analyze(CHANGE)

    [span] = exporter.get_finished_spans()
    attributes = dict(span.attributes or {})
    assert attributes["da_agent.analysis.kind"] == "explain_change"
    assert attributes["da_agent.analysis.rows"] == 1
    assert attributes["da_agent.analysis.seconds"] == 1.5


@pytest.mark.parametrize(
    "sql",
    [
        "WITH t AS (SELECT day, AVG(amount) AS revenue FROM orders GROUP BY day) "
        "SELECT day, revenue FROM t",
        "SELECT day, revenue FROM (SELECT day, SUM(a) / COUNT(*) AS revenue FROM o GROUP BY day) s",
        "WITH t AS (SELECT day, AVG(amount) AS aov FROM orders GROUP BY day) "
        "SELECT day, aov AS revenue FROM t",
    ],
)
def test_an_average_inside_a_cte_or_subquery_is_not_additive(sql: str) -> None:
    problem = additive_problem(sql, "revenue")

    assert problem is not None and "sums and counts" in problem


def test_a_sum_inside_a_cte_is_additive() -> None:
    sql = (
        "WITH t AS (SELECT day, branch, SUM(amount) AS revenue FROM orders GROUP BY ALL) "
        "SELECT day, branch, revenue FROM t"
    )
    assert additive_problem(sql, "revenue") is None


BALANCE_SQL = (
    "SELECT day AS moved_on, total AS amount, order_id, customer, day AS opened FROM orders "
    "UNION ALL SELECT paid_at, -amount, order_id, customer, NULL FROM payments"
)
BALANCE = {
    "kind": "balance",
    "sql": BALANCE_SQL,
    "x": "moved_on",
    "y": "amount",
    "dimensions": ["order_id", "customer"],
    "as_of": "2025-11-12",
    "opened": "opened",
    "ages": [7, 15],
}


def test_balance_arguments_are_read() -> None:
    request = parse_analyze(BALANCE)

    assert (request.kind, request.dimensions) == ("balance", ("order_id", "customer"))
    assert (request.as_of, request.opened, request.ages) == (
        dt.date(2025, 11, 12),
        "opened",
        (7, 15),
    )


def test_a_plain_balance_needs_only_a_day() -> None:
    request = parse_analyze({k: v for k, v in BALANCE.items() if k not in ("opened", "ages")}
                            | {"dimensions": []})  # fmt: skip

    assert (request.dimensions, request.opened, request.ages) == ((), None, ())


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        ({"as_of": None}, "as_of"),
        ({"as_of": "12/11/2025"}, "as_of"),
        ({"dimensions": ["a", "b", "c"]}, "dimensions"),
        ({"dimensions": "order_id"}, "dimensions"),
        ({"opened": None}, "opened"),
        ({"dimensions": []}, "item"),
        ({"ages": [15, 7]}, "increasing"),
        ({"ages": [1, 2, 3, 4, 5, 6]}, "ages"),
        ({"ages": [-1, 7]}, "ages"),
        ({"ages": "7,15"}, "ages"),
        ({"opened": 5}, "opened"),
    ],
)
def test_unusable_balance_arguments_are_refused(change: dict[str, Any], fragment: str) -> None:
    with pytest.raises(AnalyzeArgumentError, match=fragment):
        parse_analyze(BALANCE | change)


def test_a_balance_call_reaches_the_dataset_with_its_day() -> None:
    dataset = FakeStatsDataset(StatsResult(status="ok", kind="balance", summary={"total": 60}))

    text, step = analyze(BALANCE, dataset)

    assert step.ok
    [call] = dataset.calls
    assert (call["kind"], call["as_of"]) == ("balance", dt.date(2025, 11, 12))
    assert (call["opened"], call["ages"]) == ("opened", [7, 15])
    payload = json.loads(text)
    assert payload["arguments"]["as_of"] == "2025-11-12"
    assert payload["summary"] == {"total": 60}


def test_the_balance_directive_asks_for_signed_movements() -> None:
    directive = analysis_directive("balance")

    assert "'balance'" in directive and "UNION ALL" in directive
    assert directive != analysis_directive("trend").replace("trend", "balance")


@pytest.mark.parametrize("change", [{"ages": [7, 100_001]}, {"opened": "o" * 201}])
def test_balance_arguments_past_the_request_limits_are_refused_early(
    change: dict[str, Any],
) -> None:
    with pytest.raises(AnalyzeArgumentError):
        parse_analyze(BALANCE | change)


COMPARE = {
    "kind": "compare_groups",
    "sql": "SELECT branch, amount FROM orders",
    "x": "branch",
    "y": "amount",
}


def test_a_named_test_is_read() -> None:
    assert parse_analyze(COMPARE | {"test": "anova"}).test == "anova"


@pytest.mark.parametrize("extra", [{}, {"test": ""}, {"test": None}, {"test": "auto"}])
def test_no_test_means_the_default(extra: dict[str, Any]) -> None:
    """Small models fill optional arguments with a blank or a word for "you choose"."""
    assert parse_analyze(COMPARE | extra).test is None
    assert parse_analyze(COMPARE | {"kind": "trend"} | extra).test is None


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        ({"test": "shapiro"}, "welch"),
        ({"test": "chi-square"}, "welch"),
        ({"test": 5}, "welch"),
        ({"kind": "distribution", "test": "anova"}, "shapiro"),
        ({"kind": "trend", "test": "welch"}, "compare_groups"),
    ],
)
def test_a_test_of_another_kind_is_refused(change: dict[str, Any], fragment: str) -> None:
    with pytest.raises(AnalyzeArgumentError, match=fragment):
        parse_analyze(COMPARE | change)


@pytest.mark.parametrize(
    ("written", "test"),
    [
        ("t-test", "welch"),
        ("Welch's t-test", "welch"),
        ("Student's t-test", "student"),
        ("one-way ANOVA", "anova"),
        ("Mann-Whitney U", "mann_whitney"),
        ("Kruskal-Wallis", "kruskal"),
    ],
)
def test_common_names_of_a_test_are_read(written: str, test: str) -> None:
    assert parse_analyze(COMPARE | {"test": written}).test == test


def test_common_names_of_a_normality_test_are_read() -> None:
    shape = COMPARE | {"kind": "distribution"}
    assert parse_analyze(shape | {"test": "Shapiro-Wilk"}).test == "shapiro"
    assert parse_analyze(shape | {"test": "Kolmogorov-Smirnov test"}).test == "ks"


def test_a_distribution_needs_no_x() -> None:
    request = parse_analyze(
        {"kind": "distribution", "sql": "SELECT amount FROM orders", "y": "amount"}
    )

    assert (request.x, request.y) == ("amount", "amount")


def test_the_contract_and_the_sandbox_know_the_same_tests() -> None:
    assert TESTS == {"compare_groups": GROUP_TESTS, "distribution": SHAPE_TESTS}
    assert set(get_args(StatsTest)) == {*GROUP_TESTS, *SHAPE_TESTS}


@pytest.mark.parametrize("kind", ["compare_groups", "distribution"])
def test_a_statistical_test_reaches_the_dataset_and_returns_guidance(kind: str) -> None:
    name = {"compare_groups": "anova", "distribution": "ks"}[kind]
    dataset = FakeStatsDataset(StatsResult(status="ok", kind=kind, summary={"p_value": 0.02}))

    text, step = analyze(COMPARE | {"kind": kind, "test": name}, dataset)

    assert step.ok
    assert dataset.calls[0]["test"] == name
    payload = json.loads(text)
    assert payload["arguments"]["test"] == name
    assert payload["guidance"]


@pytest.mark.parametrize("kind", ["compare_groups", "distribution"])
def test_a_statistical_test_has_its_own_directive(kind: str) -> None:
    """The shared directive asks for one row per period or item; these need the raw rows."""
    directive = analysis_directive(kind)

    assert f"'{kind}'" in directive and "one row per" in directive
    assert directive != KIND_DIRECTIVE.format(kind=kind)


@pytest.mark.parametrize("kind", ANALYZE_KINDS)
def test_every_kind_is_explained_to_both_planners(kind: str) -> None:
    assert kind in ANALYSIS_FIELD
    assert f'"{kind}"' in DEEP_PLAN_PROMPT
