"""Balance: what remains at the end of a day, from signed movements (design 2026-12-01)."""

import datetime as dt
from pathlib import Path
from typing import Any

import duckdb
import pytest

from da_agent.storage.stats import StatsError, run_stats

DAY = dt.date(2025, 11, 12)


@pytest.fixture
def database(tmp_path: Path) -> Path:
    """Orders and later payments. At the end of 2025-11-12: O1 paid, O2 owes 30 (a payment at
    15:30 that day counts), O3 overpaid by 20, O4 (no customer) owes 30; O5 and a payment on the
    13th come later."""
    path = tmp_path / "dataset.duckdb"
    with duckdb.connect(str(path)) as connection:
        connection.execute(
            """
            CREATE TABLE orders AS SELECT * FROM (VALUES
                ('O1', 'C1', 100, DATE '2025-11-10'),
                ('O2', 'C1', 50, DATE '2025-11-11'),
                ('O3', 'C2', 80, DATE '2025-11-12'),
                ('O4', NULL, 30, DATE '2025-11-12'),
                ('O5', 'C2', 40, DATE '2025-11-13')
            ) AS t(order_id, customer, total, day);
            CREATE TABLE payments AS SELECT * FROM (VALUES
                ('O1', 100, TIMESTAMP '2025-11-11 09:00:00'),
                ('O2', 20, TIMESTAMP '2025-11-12 15:30:00'),
                ('O3', 100, TIMESTAMP '2025-11-12 08:00:00'),
                ('O2', 30, TIMESTAMP '2025-11-13 10:00:00')
            ) AS t(order_id, amount, paid_at);
            """
        )
    return path


MOVES = (
    "SELECT day::TIMESTAMP AS at, total AS amount, order_id, customer, day AS opened FROM orders "
    "UNION ALL SELECT p.paid_at, -p.amount, p.order_id, o.customer, o.day "
    "FROM payments p JOIN orders o USING (order_id)"
)


def balance(database: Path, sql: str = MOVES, **arguments: Any) -> dict[str, Any]:
    arguments.setdefault("as_of", DAY)
    return run_stats(
        database, "balance", sql, "at", "amount", data_start=None, data_end=None, **arguments
    )


def test_a_balance_counts_every_movement_up_to_the_end_of_the_day(database: Path) -> None:
    result = balance(database, dimensions=["order_id"])

    summary = result["summary"]
    assert (summary["total"], summary["open_items"]) == (60, 2)
    assert summary["left_out_later"] == 2
    assert (summary["negative_items"], summary["negative_total"]) == (1, -20)
    assert result["table"]["rows"] == [["O2", 30], ["O4", 30]]


def test_groups_add_open_items_and_keep_the_empty_group(database: Path) -> None:
    result = balance(database, dimensions=["order_id", "customer"])

    assert result["table"]["columns"] == ["customer", "balance", "items"]
    assert result["table"]["rows"] == [["C1", 30, 1], [None, 30, 1]]
    assert result["summary"]["groups"] == 1
    assert result["summary"]["total"] == 60
    assert any(note["code"] == "no_group" for note in result["notes"])


def test_ages_bucket_open_items_by_days_since_opened(database: Path) -> None:
    result = balance(database, dimensions=["order_id"], opened="opened", ages=[0, 1])

    ages = [(a["label"], a["total"], a["items"]) for a in result["summary"]["ages"]]
    assert ages == [("0", 30, 1), ("1", 30, 1), ("over 1", 0, 0)]


def test_ages_label_ranges(database: Path) -> None:
    result = balance(database, dimensions=["order_id"], opened="opened", ages=[7, 15])

    assert [a["label"] for a in result["summary"]["ages"]] == ["0-7", "8-15", "over 15"]
    assert result["summary"]["ages"][0]["total"] == 60


def test_without_dimensions_the_query_is_one_balance(database: Path) -> None:
    result = balance(database)

    assert (result["summary"]["total"], result["summary"]["open_items"]) == (40, 1)


def test_text_timestamps_and_decimal_amounts_are_read(database: Path) -> None:
    columns = 'CAST("at" AS VARCHAR) AS "at", CAST(amount AS DECIMAL(12, 2)) AS amount, order_id'
    sql = f"SELECT {columns} FROM ({MOVES})"  # noqa: S608
    result = balance(database, sql, dimensions=["order_id"])

    assert result["summary"]["total"] == 60


def test_rows_without_a_date_amount_or_item_are_left_out_with_notes(database: Path) -> None:
    sql = (
        f"{MOVES} UNION ALL SELECT NULL, 5, 'O9', 'C9', NULL "
        "UNION ALL SELECT TIMESTAMP '2025-11-01', NULL, 'O9', 'C9', NULL "
        "UNION ALL SELECT TIMESTAMP '2025-11-01', 7, NULL, 'C9', NULL"
    )
    result = balance(database, sql, dimensions=["order_id"])

    codes = {note["code"] for note in result["notes"]}
    assert {"missing_left_out", "no_item"} <= codes
    assert result["summary"]["total"] == 60


def test_an_item_seen_only_after_the_day_is_not_counted(database: Path) -> None:
    result = balance(database, dimensions=["order_id"])

    assert "O5" not in [row[0] for row in result["table"]["rows"]]
    assert result["summary"]["negative_items"] == 1


def test_a_day_before_every_movement_is_refused(database: Path) -> None:
    with pytest.raises(StatsError, match="2025-11-10"):
        balance(database, dimensions=["order_id"], as_of=dt.date(2025, 1, 1))


def test_the_table_keeps_the_largest_fifty(tmp_path: Path) -> None:
    path = tmp_path / "many.duckdb"
    with duckdb.connect(str(path)) as connection:
        connection.execute(
            "CREATE TABLE moves AS SELECT DATE '2025-01-01' AS at, i + 1 AS amount, "
            "'item' || i AS item FROM range(60) AS r(i)"
        )
    result = run_stats(
        path, "balance", "SELECT * FROM moves", "at", "amount",
        data_start=None, data_end=None, dimensions=["item"], as_of=DAY,
    )  # fmt: skip

    assert len(result["table"]["rows"]) == 50
    assert result["table"]["truncated"] is True
    assert result["table"]["rows"][0] == ["item59", 60]
    assert result["summary"]["open_items"] == 60


def test_an_item_whose_group_changes_takes_its_latest_group(database: Path) -> None:
    sql = f"{MOVES} UNION ALL SELECT TIMESTAMP '2025-11-12 20:00', 0, 'O2', 'C3', NULL"
    result = balance(database, sql, dimensions=["order_id", "customer"])

    assert ["C3", 30, 1] in result["table"]["rows"]
    assert any(note["code"] == "group_changed" for note in result["notes"])


def test_balance_needs_as_of(database: Path) -> None:
    with pytest.raises(StatsError, match="as_of"):
        balance(database, as_of=None)


def _moves(tmp_path: Path, rows_sql: str) -> Path:
    path = tmp_path / "moves.duckdb"
    with duckdb.connect(str(path)) as connection:
        connection.execute(f"CREATE TABLE moves AS {rows_sql}")
    return path


def _run(path: Path, **arguments: Any) -> dict[str, Any]:
    arguments.setdefault("as_of", DAY)
    return run_stats(
        path, "balance", "SELECT * FROM moves", "at", "amount",
        data_start=None, data_end=None, **arguments,
    )  # fmt: skip


def test_a_null_integer_item_is_left_out_not_named(tmp_path: Path) -> None:
    path = _moves(
        tmp_path,
        "SELECT * FROM (VALUES (DATE '2025-11-01', 5, 1), (DATE '2025-11-01', 7, NULL), "
        "(DATE '2025-11-01', 7, 2)) AS t(\"at\", amount, item)",
    )
    result = _run(path, dimensions=["item"])

    assert result["table"]["rows"] == [[2, 7], [1, 5]]
    assert any(note["code"] == "no_item" for note in result["notes"])


def test_a_null_integer_group_is_the_empty_group(tmp_path: Path) -> None:
    path = _moves(
        tmp_path,
        "SELECT * FROM (VALUES (DATE '2025-11-01', 5, 'O1', 10), "
        "(DATE '2025-11-01', 7, 'O2', NULL)) AS t(\"at\", amount, item, customer)",
    )
    result = _run(path, dimensions=["item", "customer"])

    assert result["table"]["rows"] == [[None, 7, 1], [10, 5, 1]]
    assert result["summary"]["groups"] == 1


def test_a_date_group_with_a_null_does_not_crash(tmp_path: Path) -> None:
    path = _moves(
        tmp_path,
        "SELECT * FROM (VALUES (DATE '2025-11-01', 5, 'L1', DATE '2028-11-20'), "
        "(DATE '2025-11-01', 3, 'L2', NULL)) AS t(\"at\", amount, lot, expiry)",
    )
    result = _run(path, dimensions=["lot", "expiry"])

    assert result["table"]["rows"] == [["2028-11-20", 5, 1], [None, 3, 1]]


def test_an_empty_text_item_is_left_out(tmp_path: Path) -> None:
    path = _moves(
        tmp_path,
        "SELECT * FROM (VALUES (DATE '2025-11-01', 5, 'O1'), (DATE '2025-11-01', 7, '')) "
        'AS t("at", amount, item)',
    )
    result = _run(path, dimensions=["item"])

    assert result["table"]["rows"] == [["O1", 5]]


def test_a_payment_without_a_group_does_not_move_its_item(tmp_path: Path) -> None:
    """Orders name the customer, payments do not: no item changes group."""
    path = _moves(
        tmp_path,
        "SELECT * FROM (VALUES (DATE '2025-11-01', 50, 'O1', 'C1'), "
        "(DATE '2025-11-02', -20, 'O1', NULL)) AS t(\"at\", amount, item, customer)",
    )
    result = _run(path, dimensions=["item", "customer"])

    assert result["table"]["rows"] == [["C1", 30, 1]]
    assert not any(note["code"] == "group_changed" for note in result["notes"])


@pytest.mark.parametrize("at", ["20251101", "1"])
def test_a_number_is_not_read_as_a_date(tmp_path: Path, at: str) -> None:
    path = _moves(tmp_path, f"SELECT {at} AS \"at\", 5 AS amount, 'O1' AS item")

    with pytest.raises(StatsError, match="date"):
        _run(path, dimensions=["item"])


def test_day_first_text_dates_are_refused(tmp_path: Path) -> None:
    path = _moves(
        tmp_path,
        "SELECT * FROM (VALUES ('12/11/2025', 5, 'O1'), ('13/11/2025', 5, 'O2')) "
        'AS t("at", amount, item)',
    )
    with pytest.raises(StatsError, match="ISO"):
        _run(path, dimensions=["item"])


def test_text_times_with_offsets_do_not_crash(tmp_path: Path) -> None:
    path = _moves(
        tmp_path,
        "SELECT * FROM (VALUES ('2025-11-01T10:00:00+07:00', 5, 'O1'), "
        "('2025-11-01T10:00:00+00:00', 5, 'O2')) AS t(\"at\", amount, item)",
    )
    result = _run(path, dimensions=["item"])

    assert result["summary"]["total"] == 10
