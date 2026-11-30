"""Answer-kind guard in verify (design 2026-11-30)."""

import pytest

from da_agent.agent.answer import AgentAnswer
from da_agent.agent.verify import kind_problems


@pytest.mark.parametrize(
    "question",
    ["tỉ lệ đơn huỷ là bn %", "tăng bao nhiêu phần trăm", "TANG BAO NHIEU PHAN TRAM"],
)
def test_a_number_answer_to_a_percent_question_is_a_problem(question: str) -> None:
    [problem] = kind_problems(AgentAnswer(kind="number", value=1.16), question)

    assert problem.kind == "kind"
    assert "percent" in problem.message


def test_a_percent_answer_or_a_plain_question_passes() -> None:
    assert kind_problems(AgentAnswer(kind="percent", value=1.16), "bao nhiêu %") == []
    assert kind_problems(AgentAnswer(kind="number", value=5), "bao nhiêu đơn") == []
    assert kind_problems(AgentAnswer(kind="list", value=[1, 2]), "mỗi nhóm bao nhiêu %") == []
