"""Tools the minimal agent can call. Failures return as data the model can act on."""

import json
from typing import Any, Protocol, cast

from opentelemetry import trace

from da_agent.agent.analysis import (
    ANALYZE,
    ANALYZE_SPEC,
    GUIDANCE,
    MAX_ANALYSES,
    AnalyzeArgumentError,
    StatsDataset,
    additive_problem,
    parse_analyze,
    request_json,
)
from da_agent.agent.answer import ANSWER_KINDS, ToolStep
from da_agent.agent.charts import MAKE_CHART, MAKE_CHART_SPEC, MAX_CHARTS, ChartError, chart_spec
from da_agent.agent.rules import RuleIndex
from da_agent.llm.types import ToolCall, ToolSpec
from da_agent.storage.sqlite_dataset import Column, QueryError, QueryResult, TableInfo

SUBMIT_ANSWER = "submit_answer"
SEARCH_RULES = "search_rules"
# Bounds one search result, because it stays in the conversation for the rest of the run.
MAX_RULE_CHARS = 6000

TOOL_SPECS = [
    ToolSpec(
        name="describe_dataset",
        description="List the tables, their row counts, and their visible columns.",
        parameters={"type": "object", "properties": {}},
    ),
    ToolSpec(
        name="run_sql",
        description=(
            "Run one read-only SQLite SELECT and get the result. Rows are limited, so aggregate "
            "in SQL instead of reading rows. On failure, the result explains the error."
        ),
        parameters={
            "type": "object",
            "properties": {"sql": {"type": "string", "description": "One SELECT statement."}},
            "required": ["sql"],
        },
    ),
    ToolSpec(
        name=SUBMIT_ANSWER,
        description=(
            "Submit the final answer and end the run. Use kind 'unanswerable' when the data "
            "cannot answer the question, and explain why in reason."
        ),
        parameters={
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(ANSWER_KINDS)},
                "value_json": {
                    "type": "string",
                    "description": (
                        'The answer encoded as JSON text: 4820000, 12.4, "2026-08-15", true, '
                        '"Name", ["a", "b"], or '
                        '{"columns": ["a", "b"], "rows": [["x", 1]]}. '
                        "Omit it for kind 'unanswerable'."
                    ),
                },
                "reason": {"type": "string", "description": "A short explanation."},
            },
            "required": ["kind"],
        },
    ),
]


SEARCH_RULES_SPEC = ToolSpec(
    name=SEARCH_RULES,
    description=(
        "Fetch rule sections that are listed by title in the documents. Pass a section title, "
        "its number, or keywords. Returns at most two sections."
    ),
    parameters={
        "type": "object",
        "properties": {"query": {"type": "string", "description": "Section title or keywords."}},
        "required": ["query"],
    },
)


DIALECT_HINTS = {
    "DuckDB": (
        " To find text such as a product name, match case and accents loosely, for example "
        "strip_accents(lower(name)) LIKE '%vien sui%', or ILIKE."
    ),
}


def tool_specs(
    rules: RuleIndex | None, dialect: str = "SQLite", charts: bool = False, analysis: bool = False
) -> list[ToolSpec]:
    """search_rules is offered only when there are sections to search, make_chart only when the
    run asks for charts, and analyze only when it asks for analysis on a dataset that can run it.
    run_sql names the SQL dialect of the dataset, so the model writes functions that exist."""
    hint = DIALECT_HINTS.get(dialect, "")
    specs = [
        spec.model_copy(update={"description": spec.description.replace("SQLite", dialect) + hint})
        if spec.name == "run_sql"
        else spec
        for spec in TOOL_SPECS
    ]
    if rules is not None and rules.sections:
        specs.append(SEARCH_RULES_SPEC)
    if charts:
        specs.append(MAKE_CHART_SPEC)
    if analysis:
        specs.append(ANALYZE_SPEC)
    return specs


class Dataset(Protocol):
    dialect: str

    def describe(self) -> list[TableInfo]: ...

    def query(self, sql: str) -> QueryResult: ...


def _describe_column(column: Column, rows: int) -> str:
    text = f"{column.name}:{column.type}"
    if _shows_count(column) and column.distinct is not None:
        # Whether values repeat across rows, such as an order id on order lines.
        text += " unique" if column.distinct == rows else f" {column.distinct} distinct"
    if column.value_range is not None:
        text += f" {column.value_range[0]}..{column.value_range[1]}"
    if column.source and column.source != column.name:
        text += f" (source {column.source})"
    return text


def _describe_table(table: TableInfo) -> dict[str, Any]:
    # Compact on purpose, because this text is resent on every later turn of the run.
    described: dict[str, Any] = {"name": table.name}
    if table.description:
        described["row"] = table.description
    described |= {
        "rows": table.row_count,
        "columns": ", ".join(_describe_column(column, table.row_count) for column in table.columns),
    }
    values = {column.name: list(column.values) for column in table.columns if column.values}
    if values:
        described["values"] = values
    frequent = {c.name: [list(pair) for pair in c.frequent] for c in table.columns if c.frequent}
    if frequent:
        described["frequent"] = frequent
    if table.groups:
        described["groups"] = table.groups
    return described


def _shows_count(column: Column) -> bool:
    return column.type == "VARCHAR" and not column.values and column.distinct is not None


def has_column_facts(dataset: Dataset) -> bool:
    """Whether describe_dataset shows distinct counts or frequent values, from a build profile."""
    return any(
        _shows_count(column) or bool(column.frequent)
        for table in dataset.describe()
        for column in table.columns
    )


def has_status_groups(dataset: Dataset) -> bool:
    return any(table.groups for table in dataset.describe())


def describe_tables(dataset: Dataset) -> list[dict[str, Any]]:
    """The compact schema that describe_dataset returns."""
    return [_describe_table(table) for table in dataset.describe()]


def _error(tool: str, kind: str, message: str, sql: str | None = None) -> tuple[str, ToolStep]:
    """A failed step. kind is a fixed word (see ToolStep.error_kind), safe to count anywhere."""
    return json.dumps({"error": message}, ensure_ascii=False), ToolStep(
        tool=tool, ok=False, sql=sql, error=message, error_kind=kind
    )


def execute_tool(
    call: ToolCall,
    dataset: Dataset,
    rules: RuleIndex | None = None,
    *,
    charts_left: int | None = None,
    analyses_left: int | None = None,
) -> tuple[str, ToolStep]:
    """Run a read-only tool. Returns the text for the model and a record of the step.

    charts_left is None when the run does not offer make_chart, and otherwise how many more
    charts the run may draw. analyses_left is the same for analyze.

    A crash in a tool, such as a lost sandbox, becomes an error result the model can act on
    within its turn limit. The model sees only the error type: the message may hold host paths.
    The trace keeps the full exception.
    """
    try:
        return _execute(call, dataset, rules, charts_left, analyses_left)
    except Exception as error:  # Any crash becomes a tool error, by design.
        trace.get_current_span().record_exception(error)
        message = f"the tool failed unexpectedly ({type(error).__name__}); try again once"
        sql = call.arguments.get("sql") if call.name in ("run_sql", MAKE_CHART, ANALYZE) else None
        return _error(call.name, "crash", message, sql=sql if isinstance(sql, str) else None)


def _execute(
    call: ToolCall,
    dataset: Dataset,
    rules: RuleIndex | None,
    charts_left: int | None,
    analyses_left: int | None = None,
) -> tuple[str, ToolStep]:
    if call.arguments_error:
        return _error(
            call.name, "arguments", f"could not read the tool arguments: {call.arguments_error}"
        )
    if call.name == "describe_dataset":
        tables = describe_tables(dataset)
        return json.dumps({"tables": tables}, ensure_ascii=False), ToolStep(tool=call.name, ok=True)
    if call.name == "run_sql":
        return _run_sql_on(dataset, call.arguments)
    if call.name == SEARCH_RULES and rules is not None and rules.sections:
        return _search_rules(rules, call.arguments)
    if call.name == MAKE_CHART and charts_left is not None:
        return _make_chart(dataset, call.arguments, charts_left)
    if call.name == ANALYZE and analyses_left is not None:
        return _analyze(dataset, call.arguments, analyses_left)
    offered = tool_specs(rules, charts=charts_left is not None, analysis=analyses_left is not None)
    known = [spec.name for spec in offered]
    return _error(
        call.name, "unknown_tool", f"unknown tool {call.name!r}, available tools: {known}"
    )


def _run_sql_on(dataset: Dataset, arguments: dict[str, Any]) -> tuple[str, ToolStep]:
    sql = arguments.get("sql")
    if not isinstance(sql, str):
        return _error("run_sql", "arguments", "sql is required and must be a string")
    try:
        result = dataset.query(sql)
    except QueryError as error:
        return _error("run_sql", error.kind, str(error), sql=sql)
    payload: dict[str, Any] = {
        "columns": result.columns,
        "rows": result.rows,
        "truncated": result.truncated,
    }
    # Imported here: both read SQL with modules that import this one.
    from da_agent.agent.timestamp_bounds import day_dropping_bounds
    from da_agent.agent.value_hints import value_hints

    notes = value_hints(sql, result.rows, dataset) + day_dropping_bounds(sql, dataset)
    if notes:
        payload["note"] = " ".join(notes)
    return json.dumps(payload, ensure_ascii=False, default=str), ToolStep(
        tool="run_sql", ok=True, sql=sql, row_count=len(result.rows)
    )


def _search_rules(rules: RuleIndex, arguments: dict[str, Any]) -> tuple[str, ToolStep]:
    query = arguments.get("query")
    if not isinstance(query, str) or not query.strip():
        return _error(SEARCH_RULES, "arguments", "query is required and must be a non-empty string")
    found = rules.search(query)
    if not found:
        message = f"no section matches {query!r}. Sections: {rules.titles()}"
        return _error(SEARCH_RULES, "no_match", message)
    text = "\n\n".join(section.text for section in found)[:MAX_RULE_CHARS]
    payload = {"sections": [section.title for section in found], "text": text}
    return json.dumps(payload, ensure_ascii=False), ToolStep(tool=SEARCH_RULES, ok=True)


def _make_chart(
    dataset: Dataset, arguments: dict[str, Any], charts_left: int
) -> tuple[str, ToolStep]:
    sql = arguments.get("sql")
    if not isinstance(sql, str):
        return _error(MAKE_CHART, "arguments", "sql is required and must be a string")
    if charts_left <= 0:
        return _error(MAKE_CHART, "chart", f"a run draws at most {MAX_CHARTS} charts", sql=sql)
    try:
        result = dataset.query(sql)
        spec = chart_spec(arguments, result)
    except QueryError as error:
        return _error(MAKE_CHART, error.kind, str(error), sql=sql)
    except ChartError as error:
        return _error(MAKE_CHART, "chart", str(error), sql=sql)
    rows = len(spec["data"]["values"])
    # The model gets no rows back, so it cannot cite numbers that run_sql did not return.
    payload = {"status": "drawn", "mark": spec["mark"]["type"], "rows": rows}
    return json.dumps(payload), ToolStep(
        tool=MAKE_CHART, ok=True, sql=sql, row_count=rows, chart=spec
    )


def _analyze(
    dataset: Dataset, arguments: dict[str, Any], analyses_left: int
) -> tuple[str, ToolStep]:
    """A fixed analysis (ADR 0051): arguments and additivity are checked here, the method runs in
    the sandbox. The result goes back whole, because its numbers are what the answer cites."""
    sql = arguments.get("sql") if isinstance(arguments.get("sql"), str) else None
    span = trace.get_current_span()
    try:
        request = parse_analyze(arguments)
    except AnalyzeArgumentError as error:
        return _error(ANALYZE, "arguments", str(error), sql=sql)
    span.set_attribute("da_agent.analysis.kind", request.kind)
    if analyses_left <= 0:
        message = f"a run runs at most {MAX_ANALYSES} analyses; answer with the ones above"
        return _error(ANALYZE, "analysis", message, sql=request.sql)
    if request.kind == "explain_change":
        problem = additive_problem(request.sql, request.y, dataset.dialect.lower())
        if problem is not None:
            return _error(ANALYZE, "analysis", problem, sql=request.sql)
    try:
        result = cast(StatsDataset, dataset).stats(
            request.kind,
            request.sql,
            request.x,
            request.y,
            dimensions=request.dimensions,
            before=request.before,
            after=request.after,
            periods=request.periods,
            as_of=request.as_of,
            opened=request.opened,
            ages=request.ages,
            test=request.test,
        )
    except QueryError as error:
        return _error(ANALYZE, error.kind, str(error), sql=request.sql)
    payload: dict[str, Any] = {
        "kind": request.kind,
        "arguments": request_json(request),
        "summary": result.summary,
        "table": result.table,
        "notes": result.notes,
    }
    if request.kind in GUIDANCE:
        payload["guidance"] = GUIDANCE[request.kind]
    rows = len(result.table["rows"]) if result.table else 1
    span.set_attribute("da_agent.analysis.rows", rows)
    span.set_attribute("da_agent.analysis.seconds", result.duration_seconds)
    return json.dumps(payload, ensure_ascii=False, default=str), ToolStep(
        tool=ANALYZE, ok=True, sql=request.sql, row_count=rows
    )
