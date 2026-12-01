"""The agent's structured output. Eval adapters convert it, and the core knows no contest format."""

import datetime as dt
import json
import math
import re
from dataclasses import asdict, dataclass, field
from typing import Any

ANSWER_KINDS = ("number", "percent", "date", "boolean", "text", "list", "table", "unanswerable")
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}(-[0-9]{2})?")


class InvalidAnswerError(ValueError):
    """The submitted answer is unusable. The message tells the model how to fix it."""


@dataclass(frozen=True)
class AgentAnswer:
    kind: str
    value: Any = None
    reason: str | None = None


@dataclass(frozen=True)
class ToolStep:
    """One tool call in a run. Successful queries are the evidence behind an answer."""

    tool: str
    ok: bool
    sql: str | None = None
    row_count: int | None = None
    error: str | None = None
    # A fixed word for why the step failed, safe to count in traces and dashboards: "rejected"
    # (SQL guard), "timeout", "limit", "engine", "arguments", "crash", "chart", "no_match",
    # "unknown_tool", "answer_format", "analysis" (an analysis that does not fit, ADR 0051), or
    # "repeat" (an analyze call that already returned its result).
    error_kind: str | None = None
    # The Vega-Lite spec a successful make_chart built from its query.
    chart: dict[str, Any] | None = None


@dataclass(frozen=True)
class QueryRecord:
    """A successful query and the bounded result the model saw, for reports and provenance.

    A fixed analysis (ADR 0051) is a record too: its SQL, its table as columns and rows, and in
    analysis its kind, arguments, summary, notes, and the chart code built from it."""

    sql: str
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool = False
    analysis: dict[str, Any] | None = None


@dataclass(frozen=True)
class AgentResult:
    answer: AgentAnswer | None = None
    stop_reason: str = "answered"
    steps: list[ToolStep] = field(default_factory=list)
    iterations: int = 0
    error: str | None = None
    # Set when an interactive run paused to ask the user, with stop_reason "needs_clarification".
    question_for_user: str | None = None
    # What each successful run_sql returned, in order. Numbers in the answer trace to these.
    queries: list[QueryRecord] = field(default_factory=list)
    # Each verify pass adds the problem kinds it found, or "passed" (see verify.Problem).
    verify_log: list[str] = field(default_factory=list)
    # A deep run's plan, parts, and report (ADR 0062): which steps and queries each part owns.
    deep: dict[str, Any] | None = None

    @property
    def charts(self) -> list[dict[str, Any]]:
        """The Vega-Lite specs drawn during the run, in order."""
        return [step.chart for step in self.steps if step.chart is not None]

    @property
    def analyses(self) -> list[QueryRecord]:
        """The successful fixed analyses of the run, in order."""
        return [query for query in self.queries if query.analysis is not None]


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and math.isfinite(value))


def _is_scalar(value: Any) -> bool:
    return value is None or isinstance(value, bool | str) or _is_number(value)


def _is_table(value: Any) -> bool:
    if not isinstance(value, dict) or set(value) != {"columns", "rows"}:
        return False
    columns, rows = value["columns"], value["rows"]
    if not isinstance(columns, list) or not all(isinstance(column, str) for column in columns):
        return False
    return isinstance(rows, list) and all(
        isinstance(row, list) and len(row) == len(columns) and all(_is_scalar(c) for c in row)
        for row in rows
    )


VALIDATORS = {
    "number": (_is_number, "a JSON number with no units or separators"),
    "percent": (_is_number, "a JSON number of percent points, so 12.4 means 12.4%"),
    "date": (
        lambda v: isinstance(v, str) and DATE_PATTERN.fullmatch(v) is not None,
        'a string such as "2026-08-15" or "2026-08"',
    ),
    "boolean": (lambda v: isinstance(v, bool), "true or false"),
    "text": (lambda v: isinstance(v, str), "a JSON string"),
    "list": (
        lambda v: isinstance(v, list) and all(_is_scalar(item) for item in v),
        "a JSON array of plain values",
    ),
    "table": (_is_table, 'an object such as {"columns": ["a", "b"], "rows": [["x", 1]]}'),
}


ISO_DAY = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
ISO_MONTH = re.compile(r"(\d{4})-(\d{2})")
MONTH_YEAR = re.compile(r"(\d{1,2})/(\d{4})")


def as_date(text: str) -> str | None:
    """The ISO date or month a text answer spells, or None. A day such as 1/2/2025 stays text:
    whether the day or the month comes first is not known
    (docs/design/2026-11-30-schema-facts-and-guards.md)."""
    text = text.strip()
    if match := ISO_DAY.fullmatch(text):
        try:
            return dt.date(*map(int, match.groups())).isoformat()
        except ValueError:
            return None
    if match := ISO_MONTH.fullmatch(text) or MONTH_YEAR.fullmatch(text):
        first, second = map(int, match.groups())
        year, month = (first, second) if match.re is ISO_MONTH else (second, first)
        return f"{year:04d}-{month:02d}" if 1 <= month <= 12 else None
    return None


def parse_answer(arguments: dict[str, Any]) -> AgentAnswer:
    """Validate submit_answer arguments, or raise InvalidAnswerError."""
    kind = arguments.get("kind")
    if kind not in ANSWER_KINDS:
        raise InvalidAnswerError(f"kind must be one of {list(ANSWER_KINDS)}")
    reason = arguments.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise InvalidAnswerError("reason must be a string")
    if kind == "unanswerable":
        return AgentAnswer(kind="unanswerable", reason=reason)

    raw = arguments.get("value_json")
    if not isinstance(raw, str):
        raise InvalidAnswerError("value_json is required: a string holding the answer as JSON")
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as error:
        raise InvalidAnswerError(f"value_json is not valid JSON: {error.msg}") from error

    is_valid, expected = VALIDATORS[kind]
    if not is_valid(value):
        raise InvalidAnswerError(f"for kind {kind!r}, value_json must be {expected}")
    if kind == "text" and (day := as_date(value)) is not None:
        return AgentAnswer(kind="date", value=day, reason=reason)
    return AgentAnswer(kind=kind, value=value, reason=reason)


def result_to_json(result: AgentResult) -> dict[str, Any]:
    """The result as plain JSON, for a job row or an API response."""
    return asdict(result)


def result_from_json(data: dict[str, Any]) -> AgentResult:
    answer = data.get("answer")
    return AgentResult(
        answer=AgentAnswer(**answer) if answer else None,
        stop_reason=data.get("stop_reason", "answered"),
        steps=[ToolStep(**step) for step in data.get("steps", [])],
        iterations=data.get("iterations", 0),
        error=data.get("error"),
        question_for_user=data.get("question_for_user"),
        queries=[QueryRecord(**query) for query in data.get("queries", [])],
        verify_log=list(data.get("verify_log", [])),
        deep=data.get("deep"),
    )
