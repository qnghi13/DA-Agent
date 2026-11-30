# ruff: noqa: S608 - this module compiles SQL on purpose. Identifiers go through _quote() and
# literals through _literal(); tests/unit/test_value_hints.py covers a quote in a value.
"""Value hints: "did you mean" when a text filter matches nothing (design 2026-11-30, ADR 0058).

When a query's result looks empty and one of its text filters names a value its column does not
hold, `run_sql` adds the closest values of that column, or of another text column of the table,
to its result. The agent decides what to do with them: code never rewrites the SQL, because a
close value can be a different thing (size M for size L). Results that are not empty, and filters
whose value exists, get nothing, so other runs send the same bytes. Hint queries run through the
dataset like the agent's own, and one that fails is skipped.
"""

import re
from dataclasses import dataclass
from typing import Any

from sqlglot import exp

from da_agent.agent.data_checks import Schema, _owner, _selects
from da_agent.agent.tools import Dataset
from da_agent.storage.sqlite_dataset import QueryError

MAX_FILTERS = 3
MAX_VALUES = 5
MAX_OTHER_COLUMNS = 10
MIN_SCORE = 0.8
# A literal this short contains in too many values to say anything.
MIN_CONTAINS_CHARS = 3
TEXT_TYPES = ("VARCHAR", "TEXT")
ESCAPED = re.compile(r"\\u([0-9a-fA-F]{4})")
# Scores: a value equal to the literal but for case and accents, one that contains it, and the
# lowest Jaro-Winkler similarity worth listing.
EQUAL, CONTAINS = 2.0, 1.0


@dataclass(frozen=True)
class TextFilter:
    table: str
    column: str
    value: str
    # The agent's condition with the column replaced by `value`, such as lower(value) = 'x'.
    predicate: str
    # The condition as the agent wrote it, for the hint.
    written: str
    # LIKE: the value is a fragment, looked for inside values, never scored by likeness.
    like: bool = False


def looks_empty(rows: list[list[Any]]) -> bool:
    """No row, or every cell NULL or 0: what a filter that matches nothing returns."""
    return all(cell is None or cell == 0 for row in rows for cell in row)


def _text_columns(dataset: Dataset) -> dict[str, dict[str, str]]:
    """Text columns by lower-case table, as lower-case name to the name the table uses."""
    return {
        t.name.lower(): {c.name.lower(): c.name for c in t.columns if c.type in TEXT_TYPES}
        for t in dataset.describe()
    }


def _schema(dataset: Dataset) -> Schema:
    return {t.name.lower(): {c.name.lower() for c in t.columns} for t in dataset.describe()}


def _strings(node: exp.Expr) -> list[exp.Literal]:
    return [n for n in node.find_all(exp.Literal) if n.is_string]


def _conditions(where: exp.Expr) -> list[tuple[exp.Expr, exp.Expr, list[exp.Literal], bool]]:
    """(condition, column side, string literals, is a LIKE) for each =, IN, and LIKE."""
    found = []
    for node in where.find_all(exp.EQ, exp.In, exp.Like, exp.ILike, bfs=False):
        if isinstance(node, exp.In):
            literals = [v for v in node.expressions if isinstance(v, exp.Literal) and v.is_string]
            found.append((node, node.this, literals, False))
            continue
        left, right = node.this, node.expression
        side, literal = (left, right) if isinstance(right, exp.Literal) else (right, left)
        if isinstance(literal, exp.Literal) and literal.is_string:
            found.append((node, side, [literal], isinstance(node, (exp.Like, exp.ILike))))
    return found


def text_filters(sql: str, dataset: Dataset) -> list[TextFilter]:
    """Filters of base-table text columns on string literals, in the order they appear."""
    schema, text = _schema(dataset), _text_columns(dataset)
    filters: list[TextFilter] = []
    for select in _selects(sql, "duckdb", schema):
        where = select.node.args.get("where")
        if where is None:
            continue
        for condition, side, literals, like in _conditions(where):
            columns = list(side.find_all(exp.Column))
            if len(columns) != 1:
                continue
            alias = _owner(columns[0], select.sources, schema)
            table = select.sources.get(alias or "")
            name = text.get(table or "", {}).get(columns[0].name.lower())
            if table is None or name is None:
                continue
            on_value = side.transform(
                lambda n: exp.column("value") if isinstance(n, exp.Column) else n
            )
            for literal in literals:
                if isinstance(condition, exp.In):
                    predicate = exp.EQ(this=on_value.copy(), expression=literal.copy())
                else:
                    predicate = condition.copy()
                    predicate.set("this" if condition.this is side else "expression", on_value)
                value = _unescape(literal.this.strip("%_") if like else literal.this)
                filters.append(
                    TextFilter(
                        table=table,
                        column=name,
                        value=value,
                        predicate=predicate.sql("duckdb"),
                        written=condition.sql("duckdb"),
                        like=like,
                    )
                )
    return filters


def _unescape(value: str) -> str:
    """Letters the model wrote as \\uXXXX inside SQL text, read back as letters."""
    return ESCAPED.sub(lambda m: chr(int(m.group(1), 16)), value)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _norm(sql: str) -> str:
    return f"strip_accents(replace(lower({sql}), 'đ', 'd'))"


def _score(found: TextFilter) -> str:
    """Ignoring case and accents: EQUAL for the same text, CONTAINS for a value holding the
    literal, else Jaro-Winkler similarity; a LIKE fragment scores only by being contained."""
    value, target = _norm("value"), _norm(_literal(found.value))
    contains = (
        f"WHEN {value} LIKE '%' || {target} || '%' THEN {CONTAINS} "
        if len(found.value.strip()) >= MIN_CONTAINS_CHARS
        else ""
    )
    likeness = "0.0" if found.like else f"jaro_winkler_similarity({value}, {target})"
    return f"CASE WHEN {value} = {target} THEN {EQUAL} {contains}ELSE {likeness} END"


def _best(rows: list[list[Any]], score: int) -> list[list[Any]]:
    """Rows worth listing; when one equals the literal but for case and accents, only those."""
    kept = [r for r in rows if r[score] is not None and r[score] >= MIN_SCORE]
    equal = [r for r in kept if r[score] >= EQUAL]
    return equal or kept


def _values(table: str, column: str) -> str:
    return (
        f"SELECT {_quote(column)} AS value, count(*) AS n FROM {_quote(table)} "
        f"WHERE {_quote(column)} IS NOT NULL GROUP BY 1"
    )


def _close_in_column(dataset: Dataset, found: TextFilter) -> tuple[bool, list[list[Any]]]:
    """Whether the agent's predicate matches any value, and the closest values."""
    sql = (
        f"SELECT value, n, score, bool_or(hit) OVER () AS any_hit FROM ("
        f"SELECT value, n, {_score(found)} AS score, "
        f"coalesce({found.predicate}, false) AS hit "
        f"FROM ({_values(found.table, found.column)})) "
        f"ORDER BY score DESC, n DESC, value LIMIT {MAX_VALUES}"
    )
    rows = dataset.query(sql).rows
    if not rows:
        return False, []
    return bool(rows[0][3]), _best(rows, 2)


def _close_elsewhere(dataset: Dataset, found: TextFilter, others: list[str]) -> list[list[Any]]:
    parts = [
        f"SELECT {_literal(other)} AS col, value, n, {_score(found)} AS score "
        f"FROM ({_values(found.table, other)})"
        for other in others[:MAX_OTHER_COLUMNS]
    ]
    if not parts:
        return []
    sql = (
        f"SELECT col, value, n, score FROM ({' UNION ALL '.join(parts)}) "
        f"WHERE score >= {MIN_SCORE} "
        f"ORDER BY score DESC, n DESC, value LIMIT {MAX_VALUES}"
    )
    return _best(dataset.query(sql).rows, 3)


def _listed(rows: list[list[Any]]) -> str:
    return ", ".join(f"'{v}' ({n} row{'' if n == 1 else 's'})" for v, n in rows)


def _hint(dataset: Dataset, found: TextFilter, text: dict[str, dict[str, str]]) -> str | None:
    matched, close = _close_in_column(dataset, found)
    if matched:
        return None
    start = f"No row matched {found.written}: {found.table}.{found.column} has no such value"
    if close:
        return f"{start}; closest: {_listed([[r[0], r[1]] for r in close])}."
    others = [c for c in text[found.table.lower()].values() if c != found.column]
    elsewhere = _close_elsewhere(dataset, found, others)
    if not elsewhere:
        return f"{start}, and no close value either."
    where = ", ".join(dict.fromkeys(f"{found.table}.{r[0]}" for r in elsewhere))
    return f"{start}; close values are in {where}: {_listed([[r[1], r[2]] for r in elsewhere])}."


def value_hints(sql: str, rows: list[list[Any]], dataset: Dataset) -> list[str]:
    """Hints for the text filters of an empty-looking result whose values do not exist."""
    if dataset.dialect != "DuckDB" or not looks_empty(rows):
        return []
    text = _text_columns(dataset)
    hints: list[str] = []
    for found in text_filters(sql, dataset)[:MAX_FILTERS]:
        try:
            hint = _hint(dataset, found, text)
        except QueryError:
            continue  # a hint is help, never a gate
        if hint is not None:
            hints.append(hint)
    return hints
