"""Which agent options a run job asks for (ADR 0051). Jobs queued before analysis existed carry
no analysis key, and must run as plain runs: a resumed run must not change its tools midway."""

from uuid import uuid4

import pytest

from da_agent.storage.jobs import Job
from da_agent.worker.runs import DeepRunNotSupported, RunHandler, deep_roles, graph_options


def test_a_new_api_run_asks_for_charts_and_analysis() -> None:
    options = graph_options({"charts": True, "analysis": True})

    assert options == {"charts": True, "analysis": True, "analysis_kind": None}


def test_a_job_queued_before_analysis_runs_without_it() -> None:
    assert graph_options({"question": "Total?"}) == {
        "charts": True,
        "analysis": False,
        "analysis_kind": None,
    }


def test_a_forced_kind_is_passed_on() -> None:
    options = graph_options({"analysis": True, "analysis_kind": "explain_change"})

    assert options["analysis_kind"] == "explain_change"


def test_deep_roles_come_from_the_payload_and_bad_ones_are_dropped() -> None:
    roles = {
        "table": "orders", "date": "day", "measure": {"column": "amount", "label": "doanh thu"},
        "dimensions": ["branch"],
    }  # fmt: skip
    assert deep_roles({"insight_roles": roles}) is not None
    assert deep_roles({"insight_roles": {"table": "orders"}}) is None
    assert deep_roles({}) is None


@pytest.mark.parametrize("method", ["fork", "rerun"])
def test_a_deep_job_cannot_be_forked_or_rerun(method: str) -> None:
    handler = RunHandler(llm=None, datasets=None, checkpoint_url="unused")  # type: ignore[arg-type]
    job = Job(
        id=uuid4(), workspace_id=uuid4(), kind="run", status="succeeded", attempts=1,
        max_attempts=3, last_error=None, result=None,
        payload={"question": "Thế nào?", "deep": True, "dataset_id": "x", "as_of": "2026-12-01"},
    )  # fmt: skip

    with pytest.raises(DeepRunNotSupported):
        getattr(handler, method)(job, "fork-1")
