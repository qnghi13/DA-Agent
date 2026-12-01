"""The deep graph: plan, answer each part with the run graph, then report (design 2026-12-01)."""

import json
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from da_agent.agent.answer import AgentAnswer, AgentResult, QueryRecord, ToolStep
from da_agent.agent.deep import run_deep
from da_agent.agent.loop_types import AgentLimits, Document
from da_agent.agent.stop import StopToken
from da_agent.llm.client import CostLedger, LLMClient, Route
from da_agent.llm.types import LLMRequest, LLMResponse, TransientLLMError, Usage
from da_agent.storage.sqlite_dataset import Column, TableInfo


class Shop:
    dialect = "DuckDB"

    def describe(self) -> list[TableInfo]:
        return [TableInfo(name="orders", row_count=500, columns=[Column("amount", "DOUBLE")])]


class Scripted:
    provider = "fake"

    def __init__(self, script: list) -> None:
        self.script = list(script)
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        self.requests.append(request)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return LLMResponse(content=step, usage=Usage(input_tokens=10, output_tokens=5))


def client(script: list) -> tuple[LLMClient, Scripted]:
    adapter = Scripted(script)
    return LLMClient(
        [Route(adapter, "m")], CostLedger(), sleep=lambda _: None, max_retries=0
    ), adapter


QUESTIONS = ["Doanh thu tháng 11?", "Chi nhánh nào giảm nhiều nhất?", "Có ngày nào bất thường?"]
PLAN = json.dumps(
    {
        "parts": [
            {"question": QUESTIONS[0], "analysis": None},
            {"question": QUESTIONS[1], "analysis": "explain_change"},
            {"question": QUESTIONS[2], "analysis": "outliers"},
        ]
    }
)
REPORT = json.dumps(
    {
        "summary": "Doanh thu tháng 11 là 820.",
        "findings": [{"part": 1, "text": "Tổng 820."}, {"part": 2, "text": "Q1 giảm 40."}],
        "caveat": "",
    }
)


def answered(value: float, sql: str, *, rows: list[list[Any]] | None = None) -> AgentResult:
    record = QueryRecord(sql=sql, columns=["v"], rows=rows or [[value]])
    return AgentResult(
        answer=AgentAnswer(kind="number", value=value),
        steps=[ToolStep(tool="run_sql", ok=True, sql=sql, row_count=1)],
        queries=[record],
        iterations=2,
    )


DEFAULT = {
    QUESTIONS[0]: answered(820, "SELECT 820"),
    QUESTIONS[1]: answered(40, "SELECT 40", rows=[["Q1", -40]]),
    QUESTIONS[2]: AgentResult(answer=AgentAnswer(kind="unanswerable", reason="none found")),
}


class Killed(BaseException):
    """A worker killed mid-run: nothing in the graph may catch it."""


class Parts:
    def __init__(self, outcomes: dict[str, Any] | None = None) -> None:
        self.outcomes = dict(DEFAULT if outcomes is None else outcomes)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, question: str, **kwargs: Any) -> AgentResult:
        self.calls.append((question, kwargs))
        outcome = self.outcomes[question]
        if isinstance(outcome, BaseException):
            raise outcome
        if kwargs.get("on_event") is not None:
            kwargs["on_event"]({"type": "tool", "tool": "run_sql", "ok": True})
        return outcome


def deep(llm: LLMClient, parts: Parts, **kwargs: Any) -> AgentResult:
    return run_deep(
        "Tình hình kinh doanh thế nào?", as_of="2026-12-01", dataset=Shop(),
        documents=kwargs.pop("documents", [Document(name="rules.md", text="Doanh thu = amount")]),
        llm=llm, run_id="job", limits=AgentLimits(), answer_part=parts, **kwargs,
    )  # fmt: skip


def test_parts_run_in_order_and_see_earlier_parts() -> None:
    llm, _ = client([PLAN, REPORT])
    parts = Parts()

    deep(llm, parts)

    assert [question for question, _ in parts.calls] == QUESTIONS
    first, second = parts.calls[0][1], parts.calls[1][1]
    assert [d.name for d in first["documents"]] == ["rules.md"]
    earlier = second["documents"][-1]
    assert QUESTIONS[0] in earlier.text and "820" in earlier.text and "SELECT 820" in earlier.text
    assert second["thread_id"] == "job:part-2" and second["run_id"] == "job"
    assert second["analysis_kind"] == "explain_change" and second["analysis"] is True
    assert second["charts"] is True


def test_the_result_holds_every_part_and_a_report() -> None:
    llm, _ = client([PLAN, REPORT])

    result = deep(llm, Parts())

    assert result.stop_reason == "answered"
    assert result.answer is not None and result.answer.kind == "text"
    assert "Doanh thu tháng 11 là 820." in str(result.answer.value)
    assert [q.sql for q in result.queries] == ["SELECT 820", "SELECT 40"]
    assert result.deep is not None
    shown = [(p["question"], p["stop_reason"], p["queries"]) for p in result.deep["parts"]]
    assert shown == [
        (QUESTIONS[0], "answered", [0, 1]),
        (QUESTIONS[1], "answered", [1, 2]),
        (QUESTIONS[2], "answered", [2, 2]),
    ]
    assert result.deep["summary"] == "Doanh thu tháng 11 là 820."
    assert [f["part"] for f in result.deep["findings"]] == [1, 2]
    assert result.deep["fallback"] is False


def test_resume_after_a_kill_does_not_replan_or_rerun_finished_parts() -> None:
    saver = InMemorySaver()
    llm, _ = client([PLAN])
    killing = Parts({**DEFAULT, QUESTIONS[1]: Killed()})
    with pytest.raises(Killed):
        deep(llm, killing, checkpointer=saver)

    llm, adapter = client([REPORT])
    parts = Parts()
    result = deep(llm, parts, checkpointer=saver)

    assert [question for question, _ in parts.calls] == QUESTIONS[1:]
    assert len(adapter.requests) == 1  # the report only
    assert result.stop_reason == "answered" and len(result.queries) == 2


def test_an_llm_error_in_a_part_returns_llm_error_and_keeps_finished_parts() -> None:
    saver = InMemorySaver()
    failing = Parts({**DEFAULT, QUESTIONS[1]: AgentResult(stop_reason="llm_error", error="503")})
    llm, _ = client([PLAN])

    result = deep(llm, failing, checkpointer=saver)

    assert result.stop_reason == "llm_error"
    llm, _ = client([REPORT])
    parts = Parts()
    deep(llm, parts, checkpointer=saver)
    assert [question for question, _ in parts.calls] == QUESTIONS[1:]


def test_a_provider_outage_while_planning_is_llm_error() -> None:
    llm, _ = client([TransientLLMError("503")])

    result = deep(llm, Parts())

    assert result.stop_reason == "llm_error"


def test_a_cancelled_part_stops_without_a_report() -> None:
    llm, adapter = client([PLAN])
    parts = Parts({**DEFAULT, QUESTIONS[1]: AgentResult(stop_reason="cancelled")})

    result = deep(llm, parts)

    assert result.stop_reason == "cancelled"
    assert len(adapter.requests) == 1 and len(parts.calls) == 2


def test_budget_stop_skips_remaining_parts_and_still_reports() -> None:
    first_only = json.dumps(
        {"summary": "Doanh thu 820.", "findings": [{"part": 1, "text": "820."}]}
    )
    llm, _ = client([PLAN, first_only])
    parts = Parts({**DEFAULT, QUESTIONS[1]: AgentResult(stop_reason="budget_exceeded")})

    result = deep(llm, parts)

    assert len(parts.calls) == 2
    assert result.deep is not None
    assert [p["stop_reason"] for p in result.deep["parts"]] == [
        "answered", "budget_exceeded", "skipped",
    ]  # fmt: skip
    assert result.stop_reason == "answered" and result.deep["summary"]


def test_events_are_wrapped_per_part() -> None:
    llm, _ = client([PLAN, REPORT])
    events: list[dict[str, Any]] = []

    deep(llm, Parts(), on_event=events.append)

    kinds = [e["type"] for e in events]
    assert kinds[0] == "deep_plan" and events[0]["parts"][1]["question"] == QUESTIONS[1]
    assert events[1] == {"type": "part", "part": 1, "event": {"type": "tool", "tool": "run_sql",
                                                              "ok": True}}  # fmt: skip
    assert {"type": "part_done", "part": 1, "stop_reason": "answered"} in events
    assert kinds[-2:] == ["report", "done"]


def test_a_finished_deep_run_returns_its_saved_result() -> None:
    saver = InMemorySaver()
    llm, _ = client([PLAN, REPORT])
    first = deep(llm, Parts(), checkpointer=saver)

    llm, adapter = client([])
    again = deep(llm, Parts({}), checkpointer=saver)

    assert again == first and adapter.requests == []


def test_a_deadline_after_a_part_answered_keeps_it_and_reports_from_code() -> None:
    now = [0.0]
    stop = StopToken(100.0, clock=lambda: now[0])

    class Slow(Parts):
        def __call__(self, question: str, **kwargs: Any) -> AgentResult:
            result = super().__call__(question, **kwargs)
            if question == QUESTIONS[1]:
                now[0] = 101.0
            return result

    llm, adapter = client([PLAN])
    parts = Slow()

    result = deep(llm, parts, stop=stop)

    assert len(parts.calls) == 2 and len(adapter.requests) == 1  # no report call
    assert result.deep is not None
    assert [p["stop_reason"] for p in result.deep["parts"]] == ["answered", "answered", "skipped"]
    assert result.stop_reason == "answered" and result.deep["fallback"] is True


def test_earlier_parts_are_clipped_as_conversation_turns_are() -> None:
    """Review 2026-12-01: a large table answer was resent in full to every later part."""
    rows = [[f"product {n}", n] for n in range(500)]
    big = AgentResult(
        answer=AgentAnswer(kind="table", value={"columns": ["p", "v"], "rows": rows}),
        queries=[QueryRecord(sql="SELECT p, v FROM orders" + " " * 3000, columns=["p", "v"],
                             rows=rows)],
    )  # fmt: skip
    llm, _ = client([PLAN, json.dumps({"summary": "Ổn.", "findings": []})])
    parts = Parts({**DEFAULT, QUESTIONS[0]: big})

    deep(llm, parts)

    earlier = parts.calls[1][1]["documents"][-1].text
    assert len(earlier) < 2500
    assert "product 0" in earlier


def test_a_deadline_before_the_first_part_is_the_runs_stop_reason() -> None:
    now = [0.0]

    class Late(Scripted):
        def complete(self, request: LLMRequest, model: str) -> LLMResponse:
            now[0] = 101.0
            return super().complete(request, model)

    adapter = Late([PLAN])
    llm = LLMClient([Route(adapter, "m")], CostLedger(), sleep=lambda _: None, max_retries=0)
    parts = Parts()

    result = deep(llm, parts, stop=StopToken(100.0, clock=lambda: now[0]))

    assert parts.calls == [] and result.stop_reason == "deadline_exceeded"


def test_parts_that_all_could_not_be_answered_give_an_unanswerable_answer() -> None:
    nothing = AgentResult(answer=AgentAnswer(kind="unanswerable", reason="no data"))
    llm, adapter = client([PLAN])
    parts = Parts({q: nothing for q in QUESTIONS})

    result = deep(llm, parts)

    assert len(adapter.requests) == 1  # no report call
    assert result.answer is not None and result.answer.kind == "unanswerable"
    assert result.deep is not None and result.deep["fallback"] is True


def test_a_fallback_answer_names_each_parts_question() -> None:
    bad = json.dumps({"summary": "Doanh thu 999.", "findings": []})
    llm, _ = client([PLAN, bad, bad])

    result = deep(llm, Parts())

    assert result.deep is not None and result.deep["fallback"] is True
    assert result.deep["problems"]
    assert result.answer is not None and f"{QUESTIONS[0]} 820" in str(result.answer.value)
