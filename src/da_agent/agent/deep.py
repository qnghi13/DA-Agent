"""Deep analysis: plan an open question into parts, answer each with the run graph, report.

A small LangGraph graph on the run's checkpointer (ADR 0062):

    plan -> part (once per part, in order) -> report -> END

Each part is a full run of `run_graph`, with its verify, repair, guards, and fixed analyses, on its
own thread "<thread>:part-<n>", so a killed worker resumes the deep graph at the part it was on and
the part at its last step. Costs go under the job's run id, so one budget covers every call. A
part sees the parts before it as earlier turns, so it can drill into what they found
(docs/design/2026-12-01-deep-analysis.md).
"""

import json
import operator
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Annotated, Any, NotRequired, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from opentelemetry import trace

from da_agent.agent.answer import AgentAnswer, AgentResult, result_from_json, result_to_json
from da_agent.agent.deep_plan import Part, plan_parts
from da_agent.agent.deep_report import (
    PartOutcome,
    Report,
    fallback_report,
    report_text,
    write_report,
)
from da_agent.agent.graph import EventSink, run_graph
from da_agent.agent.loop_types import AgentLimits, Document
from da_agent.agent.memory import EarlierTurn, memory_documents
from da_agent.agent.stop import CANCELLED, DEADLINE_EXCEEDED, LEASE_LOST, RunStopped, StopToken
from da_agent.agent.tools import Dataset
from da_agent.agent.vietnamese import question_language
from da_agent.ingestion.spec import InsightRoles
from da_agent.llm.client import LLMClient
from da_agent.llm.types import LLMError
from da_agent.storage.memory import MAX_TURN_SQL, MAX_TURN_TEXT, _clip

# Wall time for a whole deep run, every part included.
DEEP_SECONDS = 900.0
EARLIER_PARTS = "Earlier parts of this analysis"
# A part that ends with one of these stops the parts after it; the report is still written.
HALTS = ("budget_exceeded", DEADLINE_EXCEEDED)
SKIPPED = "skipped"

AnswerPart = Callable[..., AgentResult]


class DeepState(TypedDict):
    question: str
    as_of: str
    # Set by plan.
    parts: NotRequired[list[dict[str, Any]]]
    plan_problems: NotRequired[list[str]]
    # Each part's result JSON, in order; one entry per finished part.
    results: NotRequired[Annotated[list[dict[str, Any]], operator.add]]
    # Why the parts after the last result were not run, when they were not.
    halted: NotRequired[str | None]
    report: NotRequired[dict[str, Any] | None]


@dataclass
class DeepContext:
    dataset: Dataset
    documents: list[Document]
    llm: LLMClient
    run_id: str
    thread_id: str
    limits: AgentLimits
    stop: StopToken
    roles: InsightRoles | None = None
    sink: EventSink | None = None
    agent_version: str | None = None
    checkpointer: BaseCheckpointSaver | None = None
    answer_part: AnswerPart = run_graph


class PartProviderError(Exception):
    """A part ended with llm_error: the job retries, and the deep graph resumes at that part."""


def _emit(sink: EventSink | None, event: dict[str, Any]) -> None:
    if sink is None:
        return
    try:
        sink(event)
    except Exception as error:  # Progress is best effort: the run must not fail over it.
        trace.get_current_span().record_exception(error)


def _answer_text(result: AgentResult) -> str:
    answer = result.answer
    if answer is None:
        return f"(no answer: {result.stop_reason})"
    if answer.kind == "unanswerable":
        return f"(unanswerable: {answer.reason or ''})"
    value = answer.value
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


def _earlier_parts(results: list[dict[str, Any]]) -> list[Document]:
    """The finished parts as earlier turns, clipped as conversation turns are (ADR 0030), so a
    large answer is not resent in full to every later part."""
    turns = []
    for data in results:
        result = result_from_json(data)
        sql = result.queries[-1].sql if result.queries else None
        turns.append(
            EarlierTurn(
                _clip(str(data.get("question", "")), MAX_TURN_TEXT),
                _clip(_answer_text(result), MAX_TURN_TEXT),
                _clip(sql, MAX_TURN_SQL) if sql else None,
            )
        )
    return [replace(d, name=EARLIER_PARTS) for d in memory_documents([], turns)]


def plan_node(state: DeepState, runtime: Runtime[DeepContext]) -> dict[str, Any]:
    context = runtime.context
    context.stop.check()
    budget = context.limits.budget
    planned = plan_parts(
        state["question"], as_of=state["as_of"], dataset=context.dataset,
        documents=context.documents, roles=context.roles, llm=context.llm,
        run_id=context.run_id, budget=budget,
    )  # fmt: skip
    parts = [part.model_dump() for part in planned.parts]
    _emit(context.sink, {"type": "deep_plan", "parts": parts})
    return {
        "parts": parts,
        "plan_problems": planned.problems + ([planned.error] if planned.error else []),
    }


def part_node(state: DeepState, runtime: Runtime[DeepContext]) -> dict[str, Any]:
    context = runtime.context
    try:
        context.stop.check()
    except RunStopped as stopped:
        if stopped.reason != DEADLINE_EXCEEDED:
            raise
        return {"halted": DEADLINE_EXCEEDED}
    results = state.get("results", [])
    n = len(results) + 1
    part = Part.model_validate(state.get("parts", [])[n - 1])

    def sink(event: dict[str, Any]) -> None:
        _emit(context.sink, {"type": "part", "part": n, "event": event})

    result = context.answer_part(
        part.question,
        as_of=state["as_of"],
        dataset=context.dataset,
        documents=[*context.documents, *_earlier_parts(results)],
        llm=context.llm,
        run_id=context.run_id,
        thread_id=f"{context.thread_id}:part-{n}",
        limits=context.limits,
        checkpointer=context.checkpointer,
        charts=True,
        analysis=True,
        analysis_kind=part.analysis,
        on_event=sink,
        agent_version=context.agent_version,
        stop=context.stop,
    )
    if result.stop_reason == "llm_error":
        raise PartProviderError(result.error or "the model provider failed")
    # A cancel or a lost lease ends the deep run here, with no report.
    for reason in (result.stop_reason, context.stop.reason):
        if reason in (CANCELLED, LEASE_LOST):
            raise RunStopped(reason)
    _emit(context.sink, {"type": "part_done", "part": n, "stop_reason": result.stop_reason})
    entry = {**result_to_json(result), "question": part.question, "analysis": part.analysis}
    update: dict[str, Any] = {"results": [entry]}
    # Out of money or time: the parts after this one are skipped, and the report is written.
    halted = next((r for r in (result.stop_reason, context.stop.reason) if r in HALTS), None)
    if halted is not None:
        update["halted"] = halted
    return update


def _after_part(state: DeepState) -> str:
    if state.get("halted") or len(state.get("results", [])) >= len(state.get("parts", [])):
        return "report"
    return "part"


def _outcomes(state: DeepState) -> list[PartOutcome]:
    outcomes = []
    for data in state.get("results", []):
        result = result_from_json(data)
        outcomes.append(
            PartOutcome(
                question=data.get("question", ""), analysis=data.get("analysis"),
                stop_reason=result.stop_reason, answer=result.answer, queries=result.queries,
            )
        )  # fmt: skip
    return outcomes


def report_node(state: DeepState, runtime: Runtime[DeepContext]) -> dict[str, Any]:
    context = runtime.context
    parts = _outcomes(state)
    if context.stop.reason == DEADLINE_EXCEEDED:
        report = fallback_report(parts, question_language(state["question"]))
    else:
        context.stop.check()
        report = write_report(
            state["question"], parts, llm=context.llm, run_id=context.run_id,
            budget=context.limits.budget,
        )  # fmt: skip
    _emit(context.sink, {"type": "report", "fallback": report.fallback})
    return {"report": report.model_dump()}


def build_deep_graph(checkpointer: BaseCheckpointSaver | None = None) -> Any:
    graph = StateGraph(DeepState, context_schema=DeepContext)
    graph.add_node("plan", plan_node)
    graph.add_node("part", part_node)
    graph.add_node("report", report_node)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "part")
    graph.add_conditional_edges("part", _after_part, ["part", "report"])
    graph.add_edge("report", END)
    return graph.compile(checkpointer=checkpointer)


def deep_result(values: dict[str, Any], stop_reason: str | None = None) -> AgentResult:
    """The run's result: every part's steps and queries in order, the report as a text answer,
    and the deep record of which steps and queries belong to which part."""
    steps, queries, verify_log, iterations = [], [], [], 0
    shown: list[dict[str, Any]] = []
    for data in values.get("results", []):
        result = result_from_json(data)
        shown.append(
            {
                "question": data.get("question", ""),
                "analysis": data.get("analysis"),
                "stop_reason": result.stop_reason,
                "answer": result_to_json(result)["answer"],
                "steps": [len(steps), len(steps) + len(result.steps)],
                "queries": [len(queries), len(queries) + len(result.queries)],
            }
        )
        steps += result.steps
        queries += result.queries
        verify_log += result.verify_log
        iterations += result.iterations
    for part in values.get("parts", [])[len(shown) :]:
        end = [len(steps), len(steps)], [len(queries), len(queries)]
        shown.append(
            {
                "question": part["question"], "analysis": part.get("analysis"),
                "stop_reason": SKIPPED, "answer": None, "steps": end[0], "queries": end[1],
            }
        )  # fmt: skip
    report = values.get("report")
    record: dict[str, Any] = {
        "parts": shown,
        "summary": None,
        "findings": [],
        "caveat": "",
        "fallback": False,
        "plan_problems": list(values.get("plan_problems", [])),
    }
    answer = None
    answered = any(
        p["stop_reason"] == "answered"
        and (p["answer"] or {}).get("kind") not in (None, "unanswerable")
        for p in shown
    )
    if report is not None:
        checked = Report.model_validate(report)
        record |= checked.model_dump()
        text = report_text(checked, [str(p["question"]) for p in shown])
        # With no part answered, the report only says so: the run answers that it cannot.
        answer = (
            AgentAnswer(kind="text", value=text)
            if answered
            else AgentAnswer(kind="unanswerable", reason=text)
        )
    if stop_reason is None:
        ran = [p for p in shown if p["stop_reason"] != SKIPPED]
        first = str(ran[0]["stop_reason"]) if ran else str(values.get("halted") or "abstained")
        stop_reason = "answered" if answer is not None and ran else first
    return AgentResult(
        answer=answer if stop_reason == "answered" else None,
        stop_reason=stop_reason,
        steps=steps,
        iterations=iterations,
        queries=queries,
        verify_log=verify_log,
        deep=record,
    )


def run_deep(
    question: str,
    *,
    as_of: str,
    dataset: Dataset,
    documents: list[Document],
    llm: LLMClient,
    run_id: str,
    limits: AgentLimits | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
    thread_id: str | None = None,
    roles: InsightRoles | None = None,
    on_event: EventSink | None = None,
    agent_version: str | None = None,
    stop: StopToken | None = None,
    answer_part: AnswerPart = run_graph,
) -> AgentResult:
    """Answer an open question in parts, or continue the deep run saved under thread_id.

    A part or plan that fails at the provider gives stop_reason llm_error and keeps the
    checkpoint, so a later call resumes; a cancel or a lost lease ends the run with no report."""
    limits = limits or AgentLimits()
    stop = stop or StopToken(DEEP_SECONDS)
    thread = thread_id or run_id
    context = DeepContext(
        dataset=dataset, documents=documents, llm=llm, run_id=run_id, thread_id=thread,
        limits=limits, stop=stop, roles=roles, sink=on_event, agent_version=agent_version,
        checkpointer=checkpointer, answer_part=answer_part,
    )  # fmt: skip
    app = build_deep_graph(checkpointer)
    config: dict[str, Any] = {"configurable": {"thread_id": thread}}
    if agent_version is not None:
        config["metadata"] = {"agent_version": agent_version}
    saved = app.get_state(config) if checkpointer is not None else None
    tracer = trace.get_tracer("da_agent.agent")
    with tracer.start_as_current_span("agent.deep_run") as span:
        span.set_attribute("openinference.span.kind", "AGENT")
        span.set_attribute("da_agent.run_id", run_id)
        if saved is not None and saved.values and not saved.next:
            return deep_result(dict(saved.values))
        command: Any = None if saved is not None and saved.next else {
            "question": question, "as_of": as_of,
        }  # fmt: skip
        latest: dict[str, Any] = {}
        try:
            for values in app.stream(command, config, context=context, stream_mode="values"):
                latest = dict(values)
        except (PartProviderError, LLMError) as error:
            current = dict(app.get_state(config).values) if checkpointer is not None else latest
            result = deep_result(current, "llm_error")
            result = replace(result, error=str(error)[:500])
        except RunStopped as stopped:
            current = dict(app.get_state(config).values) if checkpointer is not None else latest
            result = deep_result(current, stopped.reason)
        else:
            result = deep_result(latest)
            _emit(on_event, {"type": "done", "stop_reason": result.stop_reason})
        span.set_attribute("da_agent.stop_reason", result.stop_reason)
        return result
