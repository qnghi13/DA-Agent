"""Insight roles: one model call names what insight cards are computed on.

Runs in the Worker after status groups (docs/design/2026-12-01-insight-cards.md). Code lists the
tables that could hold sales over time, one model call names the table, its date, the measure the
owner watches, the columns to split by, and the status groups that count, and code checks every
name against the build. Cell values and documents are data in the prompt, and a reply can only name
columns that exist.
"""

import html
import json
from typing import Any, get_args

from pydantic import BaseModel, ValidationError

from da_agent.ingestion.build import MAX_KNOWN_VALUES, BuildReport, TableBuild
from da_agent.ingestion.spec import InsightRoles, MeasureRole, StatusLabel
from da_agent.ingestion.status_groups import FRAME_TAG, _parse
from da_agent.llm.client import LLMClient, RunBudget
from da_agent.llm.types import LLMError, LLMRequest, Message

STATUS_LABELS: tuple[str, ...] = get_args(StatusLabel)
DATE_TYPES = ("date", "datetime")
NUMBER_TYPES = ("money", "quantity", "integer", "number")
MIN_ROWS = 30
MAX_TABLES = 10
MAX_DIMENSIONS = 4
MAX_LABEL_CHARS = 40
MAX_OUTPUT_TOKENS = 4_000


class TableCandidate(BaseModel):
    table: str
    row: str
    rows: int
    columns: list[dict[str, Any]]
    # The status group column of the table, with its labels, when status groups exist.
    groups: dict[str, list[str]] = {}


class InsightRolesResult(BaseModel):
    roles: InsightRoles | None = None
    attempts: int = 0
    problems: list[str] = []
    error: str | None = None
    none_reason: str | None = None


def _group_columns(table: TableBuild) -> dict[str, list[str]]:
    """Group columns (ADR 0057) by name, with the labels their status column uses."""
    found: dict[str, list[str]] = {}
    for index, column in enumerate(table.columns):
        if not column.status_groups:
            continue
        later = table.columns[index + 1 :]
        group = next((c for c in later if c.source == column.source and not c.status_groups), None)
        if group is not None:
            found[group.name] = sorted(set(column.status_groups.values()))
    return found


def _column_line(column: Any) -> dict[str, Any]:
    line: dict[str, Any] = {"name": column.name, "type": column.type}
    if column.type == "text":
        if column.values and len(column.values) <= MAX_KNOWN_VALUES:
            line["values"] = list(column.values)
        elif column.distinct is not None:
            line["distinct"] = column.distinct
    elif column.number_mean is not None:
        line["mean"] = column.number_mean
    return line


def _is_candidate(table: TableBuild) -> bool:
    return (
        table.error is None
        and table.rows >= MIN_ROWS
        and any(c.type in DATE_TYPES for c in table.columns)
        and any(c.type in NUMBER_TYPES for c in table.columns)
    )


def roles_candidates(report: BuildReport) -> list[TableCandidate]:
    """Tables with a date, a number column, and enough rows, largest first."""
    tables = sorted((t for t in report.tables if _is_candidate(t)), key=lambda t: -t.rows)
    found = []
    for table in tables[:MAX_TABLES]:
        groups = _group_columns(table)
        columns = [_column_line(c) for c in table.columns if c.name not in groups]
        found.append(
            TableCandidate(
                table=table.name, row=table.description, rows=table.rows, columns=columns,
                groups=groups,
            )
        )  # fmt: skip
    return found


def check_roles(data: object, report: BuildReport) -> tuple[InsightRoles | None, list[str]]:
    """The roles a reply names, when every name fits the build; otherwise the problems."""
    if not isinstance(data, dict):
        return None, ['reply with one JSON object, or {"none": "<reason>"}']
    tables = {t.name: t for t in report.tables if _is_candidate(t)}
    table = tables.get(str(data.get("table", "")))
    if table is None:
        return None, [f"table must be one of the tables listed: {sorted(tables)}"]
    kinds = {c.name: c.type for c in table.columns}
    groups = _group_columns(table)
    problems: list[str] = []
    date = str(data.get("date", ""))
    if kinds.get(date) not in DATE_TYPES:
        problems.append(f"date must be a date column of {table.name}, not {date!r}")
    measure = data.get("measure")
    column = str(measure.get("column", "")) if isinstance(measure, dict) else ""
    label = str(measure.get("label", "")).strip() if isinstance(measure, dict) else ""
    if kinds.get(column) not in NUMBER_TYPES:
        problems.append(f"measure.column must be a number column of {table.name}, not {column!r}")
    if not 1 <= len(label) <= MAX_LABEL_CHARS:
        problems.append(f"measure.label must be a short name, 1 to {MAX_LABEL_CHARS} characters")
    dimensions = data.get("dimensions") or []
    if not isinstance(dimensions, list) or len(dimensions) > MAX_DIMENSIONS:
        problems.append(f"dimensions must list at most {MAX_DIMENSIONS} text columns")
        dimensions = []
    for name in dimensions:
        if (
            kinds.get(str(name)) != "text"
            or name in groups
            or name in (date, column)
            or dimensions.count(name) > 1
        ):
            problems.append(f"dimension {name!r} must be a distinct text column of {table.name}")
    counted = data.get("counted") or []
    group_column = data.get("group_column") or (next(iter(groups)) if len(groups) == 1 else None)
    if not isinstance(counted, list) or any(label not in STATUS_LABELS for label in counted):
        problems.append(f"counted must list labels from {list(STATUS_LABELS)}")
    elif counted and not groups:
        problems.append(f"counted must be empty: {table.name} has no status group column")
    elif counted and group_column not in groups:
        problems.append(
            f"group_column must name the status group column counted applies to: {sorted(groups)}"
        )
    if problems:
        return None, problems
    try:
        roles = InsightRoles(
            table=table.name, date=date, measure=MeasureRole(column=column, label=label),
            dimensions=[str(name) for name in dimensions], counted=list(counted),
            group_column=str(group_column) if counted else None,
        )  # fmt: skip
    except ValidationError as error:
        return None, [f"the roles are not valid: {error.errors()[0]['msg']}"]
    return roles, []


def roles_fit(roles: InsightRoles, report: BuildReport) -> bool:
    """Whether saved roles still name columns of this build, so a rebuild can keep them."""
    found, _ = check_roles(roles.model_dump(mode="json"), report)
    return found is not None


SYSTEM_PROMPT = """\
You choose what a shop's data dashboard tracks. You get the tables that have a date and a number \
column, one JSON object per line, with each column's name, type, and either its values, its count \
of distinct values, or its mean. Reply with one JSON object:

{"table": "...", "date": "...", "measure": {"column": "...", "label": "..."}, \
"dimensions": ["..."], "counted": ["..."], "group_column": "..."}

- table: the table of the shop's main activity over time, usually its sales or orders.
- date: the date each row belongs to, such as the order date; not a due date or a delivery date.
- measure.column: the money or quantity the owner watches most, added up over rows: revenue, \
sales amount, or line totals. Never a unit price, an id, a rate, a balance, or a running total.
- measure.label: a short name for it in the data's own language, such as "doanh thu".
- dimensions: up to 4 text columns to split the measure by, such as branch, channel, category, or \
product; leave out ids, names of people, and free text.
- counted: when the table lists "groups", the status labels whose rows count toward the measure, \
following the documents; usually ["completed", "in_progress"]. Leave it empty otherwise.
- group_column: the group column counted applies to, the one of the order's own state rather \
than a payment or delivery state. Needed when the table lists more than one.

If no table fits, reply {"none": "<reason>"}. Copy names exactly."""


def _json_line(candidate: TableCandidate) -> str:
    text = json.dumps(candidate.model_dump(), ensure_ascii=False)
    return text.replace("<", "\\u003c")


def _user_prompt(candidates: list[TableCandidate], documents: list[dict[str, str]]) -> str:
    parts = ["Tables:", "\n".join(_json_line(c) for c in candidates)]
    for document in documents:
        name = html.escape(document["path"])
        body = FRAME_TAG.sub(r"&lt;\1", document["text"])
        parts.append(f'<document name="{name}">\n{body}\n</document>')
    parts.append("Reply with the JSON object.")
    return "\n\n".join(parts)


def propose_insight_roles(
    report: BuildReport,
    documents: list[dict[str, str]],
    llm: LLMClient,
    *,
    run_id: str,
    budget: RunBudget | None = None,
    max_attempts: int = 3,
) -> InsightRolesResult:
    """Roles for a build. No candidate, no call. An empty reply is asked again as it was; other
    problems go back as feedback. A reply that still fails after the last attempt gives none."""
    candidates = roles_candidates(report)
    result = InsightRolesResult()
    if not candidates:
        return result
    messages = [
        Message(role="system", content=SYSTEM_PROMPT),
        Message(role="user", content=_user_prompt(candidates, documents)),
    ]
    for attempt in range(1, max_attempts + 1):
        result.attempts = attempt
        request = LLMRequest(messages=messages, max_output_tokens=MAX_OUTPUT_TOKENS)
        try:
            response = llm.complete(request, run_id=run_id, budget=budget)
        except LLMError as error:
            result.error = str(error)[:500]
            break
        if not (response.content or "").strip():
            result.problems = ["the reply was empty"]
            continue
        data = _parse(response.content)
        if isinstance(data, dict) and "none" in data:
            result.none_reason = str(data["none"])[:300]
            result.problems = []
            break
        roles, problems = check_roles(data, report)
        result.roles, result.problems = roles, problems
        if roles is not None:
            break
        messages.append(Message(role="assistant", content=response.content or ""))
        feedback = "\n".join(f"- {p}" for p in problems)
        messages.append(
            Message(role="user", content=f"Fix these problems and reply again:\n{feedback}")
        )
    return result
