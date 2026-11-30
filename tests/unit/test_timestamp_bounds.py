"""A date-only bound on a timestamp drops the rest of that day (design 2026-11-30)."""

import datetime as dt
import json

import duckdb
import pytest

from da_agent.agent.timestamp_bounds import day_dropping_bounds
from da_agent.agent.tools import execute_tool
from da_agent.llm.types import ToolCall
from da_agent.storage.sqlite_dataset import Column, QueryResult, TableInfo


class DuckDataset:
    """payments.paid_at holds times; orders.paid_at is a plain date of the same name."""

    dialect = "DuckDB"

    def __init__(self) -> None:
        self.connection = duckdb.connect()
        self.connection.execute("CREATE TABLE payments (paid_at TIMESTAMP, amount BIGINT)")
        self.connection.execute("CREATE TABLE orders (paid_at DATE, total BIGINT)")
        self.connection.executemany(
            "INSERT INTO payments VALUES (?, ?)",
            [(dt.datetime(2026, 8, 14, 0, 0), 10), (dt.datetime(2026, 8, 14, 15, 30), 20)],
        )

    def describe(self) -> list[TableInfo]:
        return [
            TableInfo("payments", 2, [Column("paid_at", "TIMESTAMP"), Column("amount", "BIGINT")]),
            TableInfo("orders", 0, [Column("paid_at", "DATE"), Column("total", "BIGINT")]),
        ]

    def query(self, sql: str) -> QueryResult:
        cursor = self.connection.execute(sql)
        names = [d[0] for d in cursor.description or []]
        return QueryResult(names, [list(r) for r in cursor.fetchall()], False)


@pytest.fixture
def dataset() -> DuckDataset:
    return DuckDataset()


@pytest.mark.parametrize(
    "where",
    [
        "paid_at <= '2026-08-14'",
        "paid_at BETWEEN '2026-08-01' AND '2026-08-14'",
        "'2026-08-14' >= paid_at",
        "p.paid_at <= DATE '2026-08-14'",
        "PAID_AT <= '2026-08-14'",
    ],
)
def test_a_date_only_upper_bound_on_a_timestamp_gets_a_note(
    dataset: DuckDataset, where: str
) -> None:
    sql = "SELECT SUM(amount) FROM payments p WHERE " + where  # noqa: S608

    [message] = day_dropping_bounds(sql, dataset)

    assert "paid_at" in message.lower()
    assert "< '2026-08-15'" in message


def test_an_equal_day_on_a_timestamp_gets_a_note_to_cast(dataset: DuckDataset) -> None:
    sql = "SELECT SUM(amount) FROM payments WHERE paid_at = '2026-08-14'"

    [message] = day_dropping_bounds(sql, dataset)

    assert "CAST(paid_at AS DATE) = '2026-08-14'" in message


@pytest.mark.parametrize(
    "where",
    [
        "paid_at < '2026-08-15'",
        "paid_at >= '2026-08-01'",
        "paid_at > '2026-08-01'",
        "CAST(paid_at AS DATE) <= '2026-08-14'",
        "paid_at::DATE <= '2026-08-14'",
        "paid_at <= '2026-08-14 23:59:59'",
        "amount <= 5",
    ],
)
def test_correct_bounds_get_no_note(dataset: DuckDataset, where: str) -> None:
    sql = "SELECT SUM(amount) FROM payments WHERE " + where  # noqa: S608

    assert day_dropping_bounds(sql, dataset) == []


def test_a_date_column_of_the_same_name_gets_no_note(dataset: DuckDataset) -> None:
    sql = "SELECT SUM(total) FROM orders WHERE paid_at <= '2026-08-14'"

    assert day_dropping_bounds(sql, dataset) == []


def test_a_join_resolves_the_column_through_its_alias(dataset: DuckDataset) -> None:
    sql = (
        "SELECT SUM(o.total) FROM orders o JOIN payments p ON o.total = p.amount "
        "WHERE o.paid_at <= '2026-08-14'"
    )
    assert day_dropping_bounds(sql, dataset) == []
    flagged = sql.replace("o.paid_at <=", "p.paid_at <=")
    assert len(day_dropping_bounds(flagged, dataset)) == 1


def test_an_unqualified_name_on_both_kinds_gets_no_note(dataset: DuckDataset) -> None:
    """Ambiguous: the engine would reject it anyway, so no guess."""
    sql = (
        "SELECT 1 FROM orders JOIN payments ON orders.total = payments.amount "
        "WHERE paid_at <= '2026-08-14'"
    )
    assert day_dropping_bounds(sql, dataset) == []


def test_sql_that_does_not_parse_gets_no_note(dataset: DuckDataset) -> None:
    assert day_dropping_bounds("SELECT FROM WHERE (", dataset) == []


def test_run_sql_adds_the_note_to_its_result(dataset: DuckDataset) -> None:
    sql = "SELECT SUM(amount) AS paid FROM payments WHERE paid_at <= '2026-08-14'"

    text, step = execute_tool(ToolCall(id="1", name="run_sql", arguments={"sql": sql}), dataset)

    payload = json.loads(text)
    assert step.ok and payload["rows"] == [[10]]
    assert "< '2026-08-15'" in payload["note"]


def test_run_sql_without_a_bound_has_no_note(dataset: DuckDataset) -> None:
    sql = "SELECT SUM(amount) AS paid FROM payments WHERE paid_at < '2026-08-15'"

    text, _ = execute_tool(ToolCall(id="1", name="run_sql", arguments={"sql": sql}), dataset)

    assert "note" not in json.loads(text)


@pytest.mark.parametrize(
    "sql",
    [
        "WITH x AS (SELECT CAST(paid_at AS DATE) AS paid_at, amount FROM payments) "
        "SELECT SUM(amount) FROM x WHERE paid_at <= '2026-08-14'",
        "SELECT SUM(amount) FROM (SELECT CAST(paid_at AS DATE) AS paid_at, amount FROM payments) "
        "WHERE paid_at <= '2026-08-14'",
        "SELECT CAST(paid_at AS DATE) AS paid_at, SUM(amount) FROM payments GROUP BY 1 "
        "HAVING paid_at <= '2026-08-14'",
    ],
)
def test_a_column_cast_to_a_date_under_its_own_name_gets_no_note(
    dataset: DuckDataset, sql: str
) -> None:
    assert day_dropping_bounds(sql, dataset) == []


def test_a_bound_inside_a_cte_on_the_timestamp_gets_a_note(dataset: DuckDataset) -> None:
    sql = (
        "WITH x AS (SELECT amount FROM payments WHERE paid_at <= '2026-08-14') "
        "SELECT SUM(amount) FROM x"
    )
    assert len(day_dropping_bounds(sql, dataset)) == 1
