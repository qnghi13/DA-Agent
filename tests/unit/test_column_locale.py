"""Per-column reading rules: decimal marks for numbers, order and unix time for dates."""

import re

import duckdb

from da_agent.ingestion.locale import (
    NUMBER_EVIDENCE_SQL,
    DateEvidence,
    DateReading,
    NumberEvidence,
    NumberReading,
    column_mark,
    dataset_readings,
    date_reading,
    effective_formats,
)
from da_agent.ingestion.sqltext import lit, number_sql


def test_column_mark_from_one_sided_evidence() -> None:
    assert column_mark(NumberEvidence(dot=3)) == "."
    assert column_mark(NumberEvidence(comma=1)) == ","
    assert column_mark(NumberEvidence()) is None
    assert column_mark(NumberEvidence(dot=2, comma=1)) is None
    assert column_mark(NumberEvidence(dot=5, round_thousands=1)) is None


def test_undecided_columns_borrow_only_with_no_evidence_and_agreement() -> None:
    readings = dataset_readings(
        {
            "a": NumberEvidence(dot=4),
            "b": NumberEvidence(),
            "c": NumberEvidence(round_thousands=2),
            "d": NumberEvidence(dot=1, comma=1),
        }
    )

    assert readings["a"] == NumberReading(decimal_mark=".", source="column")
    assert readings["b"] == NumberReading(decimal_mark=".", source="dataset")
    assert readings["c"] == NumberReading()
    assert readings["d"] == NumberReading()


def test_no_borrowing_when_decided_columns_disagree() -> None:
    readings = dataset_readings(
        {"a": NumberEvidence(dot=1), "b": NumberEvidence(comma=1), "c": NumberEvidence()}
    )

    assert readings["c"] == NumberReading()


def test_no_borrowing_without_any_decided_column() -> None:
    assert dataset_readings({"a": NumberEvidence()}) == {"a": NumberReading()}


def test_evidence_patterns() -> None:
    cases = {
        "dot": ["18.27", "0.5", "3.14159", "-1,234.5", "1,234,567", "0.123", "-0.250"],
        "comma": ["2,5", "1.234,5", "1.350.000", "-0,25", "0,125"],
        "round_thousands": ["22.000", "22,000", "-5.000", "49.900", "125.500", "1.500", "3,450"],
        "local_suffix": ["49.900đ", "1.200.000 VND", "25000k", "1.5tr", "15 nghìn"],
        None: ["12.345", "1,234", "7", "abc", "1 234", "0.000", "1.5 kg"],
    }
    for kind, values in cases.items():
        for value in values:
            matched = [
                name
                for name, pattern in NUMBER_EVIDENCE_SQL.items()
                if re.fullmatch(pattern, value)
            ]
            assert matched == ([kind] if kind else []), value


def test_number_sql_with_a_mark() -> None:
    connection = duckdb.connect()

    def read(value: str, mark: str | None) -> float:
        return connection.execute(f"SELECT {number_sql(lit(value), mark)}").fetchone()[0]  # type: ignore[index]

    assert read("12.345", ".") == 12.345
    assert read("1,234.5", ".") == 1234.5
    assert read("12,345", ",") == 12.345
    assert read("1.234,5", ",") == 1234.5
    assert read("1.5tr", ".") == 1_500_000
    assert read("25000k", ",") == 25_000_000
    assert read("12.345", None) == 12345
    # A currency suffix is Vietnamese whatever the column's mark: 49.900đ is 49,900 dong.
    assert read("49.900đ", ".") == 49900
    assert read("1.200.000đ", ".") == 1_200_000


def test_number_sql_without_a_mark_is_unchanged() -> None:
    assert number_sql("x", None) == number_sql("x")


def test_one_sided_proof_sets_the_order() -> None:
    assert date_reading(DateEvidence(day_first=3, non_blank=9), ["mdy"]) == DateReading(
        order="dmy", source="values"
    )
    assert date_reading(DateEvidence(month_first=1, non_blank=9), ["dmy"]) == DateReading(
        order="mdy", source="values"
    )
    assert date_reading(
        DateEvidence(day_first=1, month_first=1, non_blank=9), ["dmy"]
    ) == DateReading(order="dmy")
    assert date_reading(DateEvidence(non_blank=9), []) == DateReading()


def test_effective_formats_replace_or_add_the_order() -> None:
    proven_dmy = DateReading(order="dmy", source="values")
    assert effective_formats(["mdy", "excel_serial"], proven_dmy) == ["excel_serial", "dmy"]
    assert effective_formats(["ymd"], proven_dmy) == ["ymd", "dmy"]
    assert effective_formats(["dmy"], DateReading(order="dmy")) == ["dmy"]


def test_unix_only_when_every_value_is_unix() -> None:
    assert date_reading(DateEvidence(unix=24, non_blank=24), []).unix
    assert not date_reading(DateEvidence(unix=23, non_blank=24), []).unix
    assert not date_reading(DateEvidence(), []).unix


def test_local_suffixes_block_borrowing() -> None:
    readings = dataset_readings({"a": NumberEvidence(dot=2), "b": NumberEvidence(local_suffix=3)})

    assert readings["b"] == NumberReading()
