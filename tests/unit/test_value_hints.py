"""Value hints: "did you mean" when a text filter matches nothing (design 2026-11-30)."""

import json
from typing import Any

import duckdb
import pytest

from da_agent.agent.tools import execute_tool
from da_agent.agent.value_hints import looks_empty, text_filters, value_hints
from da_agent.llm.types import ToolCall
from da_agent.storage.sqlite_dataset import Column, QueryError, QueryResult, TableInfo

ROWS = [
    ("D1", "2025-01-01", "Vinataba", "Khách lẻ", 100),
    ("D2", "2025-01-02", "Vinataba", "Lê Văn An", 100),
    ("D3", "2025-01-02", "Vinataba", "Khách lẻ", 100),
    ("D4", "2025-01-03", "Cà phê sữa", "Khách lẻ", 30),
    ("D5", "2025-01-03", "Cà phê sữa", "Lê Văn An", 30),
    ("D6", "2025-01-04", "Đá mi bụi", "Khách lẻ", 500),
    ("D7", "2025-01-04", "Kẹo O'Star", "Khách lẻ", 5),
    ("D8", "2025-01-05", "Đá mi sàng", "Đoàn Mai Phúc", 400),
]


class DuckDataset:
    """An in-memory DuckDB dataset, as SandboxDataset presents one to the agent."""

    dialect = "DuckDB"

    def __init__(self, fail_after: int | None = None) -> None:
        self.connection = duckdb.connect()
        self.connection.execute(
            "CREATE TABLE sales (order_id VARCHAR, day DATE, product_name VARCHAR, "
            "customer VARCHAR, total BIGINT)"
        )
        self.connection.executemany("INSERT INTO sales VALUES (?, ?, ?, ?, ?)", ROWS)
        self.queries: list[str] = []
        self.fail_after = fail_after

    def describe(self) -> list[TableInfo]:
        types = {"VARCHAR": "VARCHAR", "DATE": "DATE", "BIGINT": "BIGINT"}
        columns = self.connection.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_name = 'sales' ORDER BY ordinal_position"
        ).fetchall()
        return [TableInfo("sales", len(ROWS), [Column(n, types[t]) for n, t in columns])]

    def query(self, sql: str) -> QueryResult:
        self.queries.append(sql)
        if self.fail_after is not None and len(self.queries) > self.fail_after:
            raise QueryError("timed out", "timeout")
        cursor = self.connection.execute(sql)
        names = [d[0] for d in cursor.description or []]
        return QueryResult(names, [list(r) for r in cursor.fetchall()], False)


def found(sql: str) -> list[tuple[str, str]]:
    return [(f.column, f.value) for f in text_filters(sql, DuckDataset())]


def test_equals_in_and_like_filters_on_text_columns_are_found() -> None:
    sql = (
        "SELECT sum(total) FROM sales s WHERE lower(s.product_name) = 'x' AND total = 100 "
        "AND day = '2025-01-01' AND customer IN ('a', 'b') AND product_name LIKE '%y%'"
    )

    assert found(sql) == [
        ("product_name", "x"),
        ("customer", "a"),
        ("customer", "b"),
        ("product_name", "y"),
    ]


def test_filters_on_a_cte_are_not_base_table_filters() -> None:
    sql = "WITH t AS (SELECT product_name AS p FROM sales) SELECT count(*) FROM t WHERE p = 'x'"

    assert found(sql) == []


def hints(sql: str, dataset: DuckDataset | None = None) -> list[str]:
    dataset = dataset or DuckDataset()
    rows = dataset.query(sql).rows
    return value_hints(sql, rows, dataset)


def test_a_missing_value_gets_its_closest_values() -> None:
    [hint] = hints("SELECT sum(total) FROM sales WHERE product_name = 'vinataba'")

    assert "sales.product_name" in hint and "'vinataba'" in hint
    assert "'Vinataba' (3 rows)" in hint


def test_a_contains_filter_matches_without_accents() -> None:
    [hint] = hints("SELECT count(*) FROM sales WHERE product_name LIKE '%ca phe%'")

    assert "'Cà phê sữa' (2 rows)" in hint


def test_a_value_found_in_another_column_names_that_column() -> None:
    [hint] = hints("SELECT count(*) FROM sales WHERE customer = 'da mi bui'")

    assert "sales.customer" in hint
    assert "sales.product_name" in hint and "'Đá mi bụi' (1 row)" in hint


def test_no_close_value_says_so() -> None:
    [hint] = hints("SELECT count(*) FROM sales WHERE product_name = 'xyzzy'")

    assert "no close value" in hint


def test_no_hint_when_the_value_exists_or_the_result_has_rows() -> None:
    assert (
        hints("SELECT count(*) FROM sales WHERE product_name = 'Vinataba' AND total > 1000") == []
    )
    assert (
        hints("SELECT product_name FROM sales WHERE product_name = 'vinataba' OR total = 5") == []
    )


def test_an_in_list_hints_only_the_missing_value() -> None:
    sql = (
        "SELECT count(*) FROM sales "
        "WHERE product_name IN ('Vinataba', 'ca phe sua') AND total > 1000"
    )

    [hint] = hints(sql)

    assert "'ca phe sua'" in hint and "'Cà phê sữa'" in hint


def test_a_quote_in_the_literal_is_escaped() -> None:
    [hint] = hints("SELECT count(*) FROM sales WHERE product_name = 'keo o''star'")

    assert "'Kẹo O'Star' (1 row)" in hint


def test_a_failing_hint_query_is_skipped() -> None:
    dataset = DuckDataset(fail_after=1)  # the agent's own query runs; every hint query fails

    assert hints("SELECT count(*) FROM sales WHERE product_name = 'vinataba'", dataset) == []


def test_sqlite_datasets_get_no_hint() -> None:
    dataset = DuckDataset()
    dataset.dialect = "SQLite"  # type: ignore[misc]

    assert hints("SELECT count(*) FROM sales WHERE product_name = 'vinataba'", dataset) == []


@pytest.mark.parametrize(
    ("rows", "empty"),
    [([], True), ([[None]], True), ([[0, None]], True), ([[0], [3]], False), ([["x"]], False)],
)
def test_looks_empty(rows: list[list[Any]], empty: bool) -> None:
    assert looks_empty(rows) is empty


def test_run_sql_adds_a_note_only_with_hints() -> None:
    dataset = DuckDataset()

    def run(sql: str) -> dict[str, Any]:
        text, _ = execute_tool(ToolCall(id="c", name="run_sql", arguments={"sql": sql}), dataset)
        return json.loads(text)

    assert "Vinataba" in run("SELECT count(*) FROM sales WHERE product_name = 'vinataba'")["note"]
    assert "note" not in run("SELECT count(*) FROM sales WHERE product_name = 'Vinataba'")


def test_a_like_fragment_is_looked_for_inside_values_not_by_likeness() -> None:
    """'da mi' is not like the name "Đoàn Mai Phúc": a fragment is only found inside a value."""
    [hint] = hints("SELECT count(*) FROM sales WHERE lower(customer) LIKE '%da mi bu%'")

    assert "Đoàn Mai Phúc" not in hint
    assert "sales.product_name" in hint and "'Đá mi bụi' (1 row)" in hint


def test_a_value_equal_but_for_case_and_accents_is_the_only_one_listed() -> None:
    [hint] = hints("SELECT count(*) FROM sales WHERE product_name = 'da mi bui'")

    assert "'Đá mi bụi' (1 row)" in hint and "Đá mi sàng" not in hint


def test_escaped_letters_in_a_literal_are_read_as_letters() -> None:
    """The model sometimes writes Vietnamese letters as \\uXXXX inside SQL text."""
    [hint] = hints("SELECT count(*) FROM sales WHERE product_name LIKE '%k\\u1eb9o%'")

    assert "'Kẹo O'Star' (1 row)" in hint
