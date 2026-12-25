"""How a column's values are read: the decimal mark of numbers, the order and unix time of dates.

Code decides from every value of the column, not from samples or the spec model. A Vietnamese file
writes 22.000 for twenty-two thousand and 2,5 for two and a half; an English file writes 18.27 and
1,234,567. One value shaped like 12.345 can be read either way, so the column decides: values that
can be read one way only prove the mark, and when the proof conflicts or is missing the build keeps
today's rule (groups of three digits are thousands). See docs/design/2026-12-25-column-locale.md.
"""

from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel

Mark = Literal[".", ","]

# Regexes over a trimmed value. A value matches at most one of them. Each is used by Python's
# re.fullmatch in tests and DuckDB's regexp_full_match in the build.
# Three digits that are not all zeros (RE2 has no lookahead).
_NOT_ZEROS = r"([1-9]\d\d|\d[1-9]\d|\d\d[1-9])"
NUMBER_EVIDENCE_SQL: dict[str, str] = {
    # 18.27, 3.14159, 1,234.5, 1,234,567, 0.125: "." is the decimal mark. A group of three
    # after a leading zero is never thousands: nobody writes 500 as 0.500.
    "dot": (
        r"-?(\d+\.(\d{1,2}|\d{4,})|\d{1,3}(,\d{3})+\.\d+|\d{1,3}(,\d{3}){2,}"
        rf"|0\.{_NOT_ZEROS})"
    ),
    # 2,5, 1.234,5, 1.350.000, 0,125: "," is the decimal mark.
    "comma": (
        r"-?(\d+,(\d{1,2}|\d{4,})|\d{1,3}(\.\d{3})+,\d+|\d{1,3}(\.\d{3}){2,}"
        rf"|0,{_NOT_ZEROS})"
    ),
    # 22.000, 49.900, 125.500: a Vietnamese price, whose last digit is a zero. Programs drop
    # trailing zeros of decimals, so such a value is not proof of a decimal mark, and a column
    # holding one never borrows. 0.000 is zero either way, so it proves nothing.
    "round_thousands": r"-?[1-9]\d{0,2}[.,]\d\d0",
    # 49.900đ, 25000k, 1.5tr: a Vietnamese suffix, read by the local rule whatever the mark.
    "local_suffix": r"(?i)-?\d[\d.,]*\s*(k|tr|triệu|nghìn|ngàn|đ|vnd|vnđ|đồng)",
}


class NumberEvidence(BaseModel):
    """Counts of values that prove one reading, over every non-blank value of a column."""

    dot: int = 0
    comma: int = 0
    round_thousands: int = 0
    local_suffix: int = 0


class NumberReading(BaseModel):
    """The decimal mark a number column is read with. None keeps the default rule."""

    decimal_mark: Mark | None = None
    source: Literal["column", "dataset", "default"] = "default"


def column_mark(evidence: NumberEvidence) -> Mark | None:
    """The mark the column's own values prove, or None when they prove none or conflict."""
    if evidence.round_thousands:
        return None
    if evidence.dot and not evidence.comma:
        return "."
    if evidence.comma and not evidence.dot:
        return ","
    return None


def _has_evidence(evidence: NumberEvidence) -> bool:
    return bool(evidence.dot or evidence.comma or evidence.round_thousands or evidence.local_suffix)


def dataset_readings[K](evidence: Mapping[K, NumberEvidence]) -> dict[K, NumberReading]:
    """One reading per column. A column with no evidence at all takes the mark every decided
    column of the dataset agrees on. A conflict or a round amount never borrows: 22.000 read with
    "." is 22."""
    marks: dict[K, Mark | None] = {key: column_mark(found) for key, found in evidence.items()}
    decided: set[Mark] = {mark for mark in marks.values() if mark is not None}
    shared: Mark | None = decided.pop() if len(decided) == 1 else None
    readings: dict[K, NumberReading] = {}
    for key, found in evidence.items():
        mark = marks[key]
        if mark is not None:
            readings[key] = NumberReading(decimal_mark=mark, source="column")
        elif shared is not None and not _has_evidence(found):
            readings[key] = NumberReading(decimal_mark=shared, source="dataset")
        else:
            readings[key] = NumberReading()
    return readings


DateOrder = Literal["dmy", "mdy"]
# A date of three numbers with the year last, such as 13/10/2014 or 10-13-14, possibly with a time.
THREE_PART_DATE = r"^(\d{1,2})[/.-](\d{1,2})[/.-]\d{2,4}"
# Unix time between 1990 and 2100, in seconds or milliseconds.
UNIX_SECONDS = (631_152_000, 4_102_444_800)


class DateEvidence(BaseModel):
    """Counts over the non-blank values of a date column."""

    day_first: int = 0  # the first part is over 12, so it is a day
    month_first: int = 0  # the second part is over 12
    unix: int = 0  # 10 or 13 digits within UNIX_SECONDS
    non_blank: int = 0


class DateReading(BaseModel):
    """The day and month order a date column is read with, and whether it holds unix time."""

    order: DateOrder | None = None
    source: Literal["values", "spec"] = "spec"
    unix: bool = False


def date_reading(evidence: DateEvidence, spec_formats: list[str]) -> DateReading:
    """Values that prove one order override the spec's choice; otherwise the spec decides, so
    01/02/2025 alone keeps meaning what the spec model read from the samples. Unix time needs every
    value to be one, since a 10-digit number among dates is more likely an error than a date."""
    unix = evidence.non_blank > 0 and evidence.unix == evidence.non_blank
    if evidence.day_first and not evidence.month_first:
        return DateReading(order="dmy", source="values", unix=unix)
    if evidence.month_first and not evidence.day_first:
        return DateReading(order="mdy", source="values", unix=unix)
    order: DateOrder | None = (
        "dmy" if "dmy" in spec_formats else "mdy" if "mdy" in spec_formats else None
    )
    return DateReading(order=order, unix=unix)


def effective_formats(spec_formats: list[str], reading: DateReading) -> list[str]:
    """The spec's date formats with the proven order in place of the spec's dmy or mdy."""
    if reading.source != "values" or reading.order is None:
        return list(spec_formats)
    kept = [name for name in spec_formats if name not in ("dmy", "mdy")]
    return [*kept, reading.order]
