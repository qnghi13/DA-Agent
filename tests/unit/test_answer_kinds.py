"""A text answer shaped as a date or month is a date (design 2026-11-30)."""

import json

import pytest

from da_agent.agent.answer import parse_answer


def text(value: str) -> dict[str, str]:
    return {"kind": "text", "value_json": json.dumps(value)}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2025-01-30", "2025-01-30"),
        ("2025-07", "2025-07"),
        ("7/2025", "2025-07"),
        ("07/2025", "2025-07"),
        (" 2025-01-30 ", "2025-01-30"),
    ],
)
def test_date_shaped_text_becomes_a_date(value: str, expected: str) -> None:
    answer = parse_answer(text(value))

    assert (answer.kind, answer.value) == ("date", expected)


@pytest.mark.parametrize(
    "value", ["13/2025", "2025-13", "2025-02-30", "Cà phê", "1/2/2025", "2025", "0/2025"]
)
def test_other_text_stays_text(value: str) -> None:
    answer = parse_answer(text(value))

    assert (answer.kind, answer.value) == ("text", value)


def test_the_reason_is_kept() -> None:
    answer = parse_answer({**text("2025-07"), "reason": "highest month"})

    assert answer.reason == "highest month"
