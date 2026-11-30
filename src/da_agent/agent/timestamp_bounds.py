"""A date-only upper bound on a timestamp column, which drops the rest of that day.

`paid_at <= '2026-08-14'` compares a timestamp with midnight, so payments later on the 14th are
left out; in biz_129 that was 68 rows of one month. Code reads the SQL and says so in the run_sql
result, and verify sends an answer back once when its evidence still has such a bound. The SQL is
never rewritten: the agent decides. See docs/design/2026-11-30-schema-facts-and-guards.md.
"""

import datetime as dt
import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from da_agent.agent.tools import Dataset

TIMESTAMP = "TIMESTAMP"
DAY_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Comparisons whose literal side is an upper bound when the column is on the left.
UPPER = (exp.LTE, exp.EQ)
FLIPPED_UPPER = (exp.GTE, exp.EQ)


def _day(node: exp.Expr) -> dt.date | None:
    """A date literal with no time part, such as '2026-08-14' or DATE '2026-08-14'."""
    while isinstance(node, exp.Cast | exp.TryCast):
        node = node.this
    if not (isinstance(node, exp.Literal) and node.is_string and DAY_ONLY.match(node.this)):
        return None
    try:
        return dt.date.fromisoformat(node.this)
    except ValueError:
        return None


def _bound(node: exp.Expr) -> tuple[exp.Column, dt.date, bool] | None:
    """(column, day, is_equality) for an upper bound of a bare column by a date-only literal."""
    if isinstance(node, exp.Between):
        column, day = node.this, _day(node.args["high"])
        return (column, day, False) if isinstance(column, exp.Column) and day else None
    left, right = node.this, node.expression
    if isinstance(left, exp.Column) and isinstance(node, UPPER):
        column, day = left, _day(right)
    elif isinstance(right, exp.Column) and isinstance(node, FLIPPED_UPPER):
        column, day = right, _day(left)
    else:
        return None
    return (column, day, isinstance(node, exp.EQ)) if day else None


Schema = dict[str, dict[str, str]]


def _sources(select: exp.Select, schema: Schema, ctes: set[str]) -> dict[str, str]:
    """Base tables in the SELECT's own FROM and JOINs, by alias. CTEs and subqueries are left
    out: a column they output may be a cast of a timestamp under the same name."""
    from_ = select.args.get("from_")
    nodes = [from_.this] if from_ is not None else []
    nodes += [join.this for join in select.args.get("joins") or []]
    found: dict[str, str] = {}
    for node in nodes:
        if isinstance(node, exp.Table) and not node.args.get("db"):
            name = node.name.lower()
            if name in schema and name not in ctes:
                found[node.alias_or_name.lower()] = name
    return found


def _renamed(select: exp.Select, name: str) -> bool:
    """The SELECT outputs a computed value under this name, such as CAST(ts AS DATE) AS ts."""
    return any(
        isinstance(e, exp.Alias) and e.alias.lower() == name and not isinstance(e.this, exp.Column)
        for e in select.expressions
    )


def _is_timestamp(column: exp.Column, schema: Schema, ctes: set[str]) -> bool:
    select = column.find_ancestor(exp.Select)
    if select is None:
        return False
    sources = _sources(select, schema, ctes)
    name, qualifier = column.name.lower(), column.table.lower()
    if qualifier:
        table = sources.get(qualifier)
        return table is not None and schema[table].get(name) == TIMESTAMP
    if _renamed(select, name):
        return False
    found = {schema[table][name] for table in sources.values() if name in schema[table]}
    return found == {TIMESTAMP}


def _message(column: str, day: dt.date, equality: bool) -> str:
    if equality:
        return (
            f"{column} holds date and time, so {column} = '{day}' matches only {day} 00:00:00; "
            f"to match the whole day, use CAST({column} AS DATE) = '{day}'."
        )
    following = day + dt.timedelta(days=1)
    return (
        f"{column} holds date and time, so an upper bound of '{day}' on it ends at {day} "
        f"00:00:00 and leaves out the rest of that day; to include {day}, use "
        f"{column} < '{following}'."
    )


def day_dropping_bounds(sql: str, dataset: Dataset) -> list[str]:
    """One message per date-only upper bound on a timestamp column. Empty when there is none or
    when the SQL does not parse."""
    try:
        tree = sqlglot.parse_one(sql, read=dataset.dialect.lower())
    except ParseError:
        return []
    schema = {
        table.name.lower(): {c.name.lower(): c.type.upper() for c in table.columns}
        for table in dataset.describe()
    }
    ctes = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    messages: list[str] = []
    for node in tree.find_all(exp.Between, exp.LTE, exp.GTE, exp.EQ):
        found = _bound(node)
        if found is None or not _is_timestamp(found[0], schema, ctes):
            continue
        message = _message(found[0].name, found[1], found[2])
        if message not in messages:
            messages.append(message)
    return messages
