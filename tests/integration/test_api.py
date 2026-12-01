"""The HTTP API: workspace keys, uploads, spec approval, runs, reports, audit, and isolation.

Handlers only read and write Postgres and the uploads directory; jobs are completed here directly
instead of by a worker. Needs Postgres (DA_AGENT_TEST_POSTGRES_URL).
"""

import dataclasses
import json
import threading
import time
from pathlib import Path
from typing import Any
from uuid import UUID

import psycopg
import pytest
from fastapi.testclient import TestClient

from da_agent.agent.answer import AgentAnswer, AgentResult, QueryRecord, ToolStep, result_to_json
from da_agent.api.app import ApiSettings, create_app
from da_agent.storage.datasets import DatasetStore
from da_agent.storage.db import connect
from da_agent.storage.events import RunEvents
from da_agent.storage.jobs import JobQueue
from da_agent.storage.keys import create_key, revoke_key
from da_agent.storage.workspaces import create_workspace
from tests.integration.conftest import POSTGRES_URL, apply_next_version

pytestmark = pytest.mark.integration

SPEC = {
    "tables": [
        {
            "source": "don",
            "name": "orders",
            "columns": [{"source": "Tổng", "name": "total", "type": "money"}],
        }
    ]
}


@pytest.fixture
def settings(schema: str, tmp_path: Path) -> ApiSettings:
    assert POSTGRES_URL is not None
    return ApiSettings(
        database_url=POSTGRES_URL,
        schema=schema,
        uploads_root=tmp_path / "uploads",
        max_files=3,
        max_file_bytes=1000,
    )


@pytest.fixture
def client(settings: ApiSettings) -> TestClient:
    return TestClient(create_app(settings))


@pytest.fixture
def key(conn: psycopg.Connection, workspace: UUID) -> str:
    return create_key(conn, workspace)


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def upload(client: TestClient, key: str, files: list[tuple[str, bytes]] | None = None) -> Any:
    sent = files or [("Đơn hàng.csv", b"id,total\n1,100\n"), ("README.md", b"notes")]
    return client.post(
        "/v1/datasets",
        headers=auth(key),
        data={"name": "Shop", "description": "Revenue excludes cancelled orders."},
        files=[("files", (name, body)) for name, body in sent],
    )


def proposed_dataset(client: TestClient, conn: psycopg.Connection, key: str) -> str:
    dataset_id = upload(client, key).json()["id"]
    DatasetStore(conn).mark_proposed(UUID(dataset_id), SPEC, {"tables": []}, [])
    return dataset_id


def ready_dataset(client: TestClient, conn: psycopg.Connection, key: str) -> str:
    dataset_id = proposed_dataset(client, conn, key)
    assert (
        client.post(f"/v1/datasets/{dataset_id}/approve", headers=auth(key), json={}).status_code
        == 200
    )
    return dataset_id


def audit_actions(conn: psycopg.Connection) -> list[str]:
    return [row[0] for row in conn.execute("SELECT action FROM audit_log ORDER BY id")]


# Keys


def test_requests_without_a_valid_key_are_refused_and_logged(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    assert client.get("/v1/datasets").status_code == 401
    assert client.get("/v1/datasets", headers=auth("dak_00000000_wrong")).status_code == 401
    assert client.get("/v1/datasets", headers=auth(key + "x")).status_code == 401

    assert audit_actions(conn).count("auth.failed") == 3


def test_a_key_is_stored_only_as_a_hash(conn: psycopg.Connection, key: str) -> None:
    stored = conn.execute("SELECT prefix, key_hash FROM api_keys").fetchall()

    assert len(stored) == 1
    assert key not in str(stored)
    assert key.startswith(f"dak_{stored[0][0]}_")


def test_a_revoked_key_stops_working(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    assert client.get("/v1/datasets", headers=auth(key)).status_code == 200

    revoke_key(conn, key)

    assert client.get("/v1/datasets", headers=auth(key)).status_code == 401


# Uploads


def test_an_upload_stores_files_and_queues_ingestion(
    client: TestClient, conn: psycopg.Connection, key: str, settings: ApiSettings, workspace: UUID
) -> None:
    response = upload(client, key)

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "uploaded"
    stored = sorted(p.name for p in (settings.uploads_root / body["id"]).iterdir())
    assert stored == ["Don_hang.csv", "README.md"]
    assert body["files"][0] == {"name": "Đơn hàng.csv", "stored_as": "Don_hang.csv", "bytes": 15}
    job = JobQueue(conn).claim("w", lease_seconds=30)
    assert job is not None and (job.kind, job.payload) == ("ingest", {"dataset_id": body["id"]})
    assert job.workspace_id == workspace
    assert "dataset.upload" in audit_actions(conn)


@pytest.mark.security
def test_upload_names_cannot_leave_the_upload_directory(
    client: TestClient, key: str, settings: ApiSettings
) -> None:
    response = upload(client, key, [("../../../escape.csv", b"a\n1\n")])

    assert response.status_code == 202
    assert not (settings.uploads_root.parent / "escape.csv").exists()
    assert (settings.uploads_root / response.json()["id"] / "escape.csv").is_file()


@pytest.mark.parametrize(
    ("files", "status", "code"),
    [
        ([("run.sh", b"rm -rf /")], 400, "upload.unsupported_type"),
        ([("big.csv", b"x" * 1001)], 413, "upload.too_large"),
        ([(f"f{i}.csv", b"a\n") for i in range(4)], 413, "upload.too_many_files"),
        ([], 422, None),
    ],
)
def test_bad_uploads_are_refused_and_leave_nothing_behind(
    client: TestClient,
    conn: psycopg.Connection,
    key: str,
    settings: ApiSettings,
    files: list[tuple[str, bytes]],
    status: int,
    code: str | None,
) -> None:
    sent = files or None
    response = (
        upload(client, key, sent)
        if sent
        else client.post("/v1/datasets", headers=auth(key), data={"name": "Shop"})
    )

    assert response.status_code == status
    assert response.json().get("code") == code
    assert not settings.uploads_root.exists() or not any(settings.uploads_root.iterdir())
    assert conn.execute("SELECT count(*) FROM datasets").fetchone() == (0,)


# Review


def test_a_dataset_shows_its_review_and_can_be_approved(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    dataset_id = proposed_dataset(client, conn, key)

    shown = client.get(f"/v1/datasets/{dataset_id}", headers=auth(key)).json()
    assert (shown["status"], shown["spec"]) == ("proposed", SPEC)
    approved = client.post(f"/v1/datasets/{dataset_id}/approve", headers=auth(key), json={})

    assert approved.status_code == 200 and approved.json()["status"] == "ready"
    listed = client.get("/v1/datasets", headers=auth(key)).json()
    assert [d["id"] for d in listed["datasets"]] == [dataset_id]
    assert "dataset.approve" in audit_actions(conn)


def test_approval_errors_are_explained(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    uploaded = upload(client, key).json()["id"]
    assert (
        client.post(f"/v1/datasets/{uploaded}/approve", headers=auth(key), json={}).status_code
        == 409
    )

    proposed = proposed_dataset(client, conn, key)
    invalid = client.post(
        f"/v1/datasets/{proposed}/approve", headers=auth(key), json={"spec": {"tables": "x"}}
    )
    assert invalid.status_code == 422 and "spec" in invalid.json()["detail"]


# Runs


def test_a_question_about_a_ready_dataset_queues_a_run(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    dataset_id = ready_dataset(client, conn, key)
    JobQueue(conn).claim("w", lease_seconds=30)  # the ingest job

    response = client.post(
        "/v1/runs",
        headers=auth(key),
        json={"dataset_id": dataset_id, "question": "Total revenue?", "as_of": "2026-06-28"},
    )

    assert response.status_code == 202
    run = JobQueue(conn).claim("w", lease_seconds=30)
    assert run is not None and run.id == UUID(response.json()["id"])
    assert run.payload == {
        "dataset_id": dataset_id,
        "question": "Total revenue?",
        "as_of": "2026-06-28",
        "charts": True,
        "analysis": True,
        "dataset_version": 1,
    }
    assert "run.create" in audit_actions(conn)


def test_a_deep_run_is_stored_with_the_datasets_roles_and_shown(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    """ADR 0062: the roles are copied into the payload, so a resume plans with the same ones."""
    dataset_id = ready_dataset(client, conn, key)
    JobQueue(conn).claim("w", lease_seconds=30)  # the ingest job
    roles = {"table": "orders", "date": "day", "measure": {"column": "total", "label": "doanh thu"}}
    conn.execute(
        "UPDATE datasets SET spec = jsonb_set(spec, '{insight_roles}', %s::jsonb) WHERE id = %s",
        (json.dumps(roles), dataset_id),
    )

    response = client.post(
        "/v1/runs",
        headers=auth(key),
        json={"dataset_id": dataset_id, "question": "Tình hình thế nào?", "deep": True},
    )

    assert response.status_code == 202
    run = JobQueue(conn).claim("w", lease_seconds=30)
    assert run is not None
    assert (run.payload["deep"], run.payload["analysis"]) == (True, True)
    assert run.payload["insight_roles"] == roles
    shown = client.get(f"/v1/runs/{response.json()['id']}", headers=auth(key)).json()
    assert shown["deep"] is True


def test_a_deep_run_with_a_forced_kind_is_refused(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    dataset_id = ready_dataset(client, conn, key)

    response = client.post(
        "/v1/runs",
        headers=auth(key),
        json={"dataset_id": dataset_id, "question": "Vì sao?", "deep": True,
              "analysis_kind": "trend"},
    )  # fmt: skip

    assert response.status_code == 422


def test_a_forced_analysis_kind_is_stored(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    dataset_id = ready_dataset(client, conn, key)
    JobQueue(conn).claim("w", lease_seconds=30)  # the ingest job

    response = client.post(
        "/v1/runs",
        headers=auth(key),
        json={
            "dataset_id": dataset_id,
            "question": "Vì sao giảm?",
            "analysis_kind": "explain_change",
        },
    )

    assert response.status_code == 202
    run = JobQueue(conn).claim("w", lease_seconds=30)
    assert run is not None
    assert (run.payload["analysis"], run.payload["analysis_kind"]) == (True, "explain_change")


@pytest.mark.parametrize(
    "extra",
    [{"analysis": False, "analysis_kind": "trend"}, {"analysis_kind": "regression"}],
)
def test_a_bad_analysis_request_is_422(
    client: TestClient, conn: psycopg.Connection, key: str, extra: dict
) -> None:
    dataset_id = ready_dataset(client, conn, key)

    response = client.post(
        "/v1/runs",
        headers=auth(key),
        json={"dataset_id": dataset_id, "question": "Why?", **extra},
    )

    assert response.status_code == 422


def test_new_run_uses_current_version(
    client: TestClient, conn: psycopg.Connection, key: str, workspace: UUID
) -> None:
    dataset_id = ready_dataset(client, conn, key)
    first = client.post(
        "/v1/runs", headers=auth(key), json={"dataset_id": dataset_id, "question": "Total?"}
    ).json()["id"]
    apply_next_version(conn, workspace, UUID(dataset_id))

    second = client.post(
        "/v1/runs", headers=auth(key), json={"dataset_id": dataset_id, "question": "Total?"}
    ).json()["id"]

    assert client.get(f"/v1/runs/{first}", headers=auth(key)).json()["dataset_version"] == 1
    assert client.get(f"/v1/runs/{second}", headers=auth(key)).json()["dataset_version"] == 2


def test_a_question_needs_a_ready_dataset(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    dataset_id = proposed_dataset(client, conn, key)

    response = client.post(
        "/v1/runs", headers=auth(key), json={"dataset_id": dataset_id, "question": "Total?"}
    )

    assert response.status_code == 409


def test_a_finished_run_shows_its_answer_and_report(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    dataset_id = ready_dataset(client, conn, key)
    run_id = client.post(
        "/v1/runs", headers=auth(key), json={"dataset_id": dataset_id, "question": "Total?"}
    ).json()["id"]
    assert client.get(f"/v1/runs/{run_id}", headers=auth(key)).json()["status"] == "queued"
    query = QueryRecord(sql="SELECT SUM(total) AS t FROM orders", columns=["t"], rows=[[350]])
    result = AgentResult(
        answer=AgentAnswer("number", 350),
        steps=[ToolStep(tool="run_sql", ok=True, sql=query.sql, row_count=1)],
        queries=[query],
    )
    queue = JobQueue(conn)
    while (job := queue.claim("w", lease_seconds=30)) is not None:
        queue.complete(job.id, "w", result_to_json(result) if job.kind == "run" else {})

    shown = client.get(f"/v1/runs/{run_id}", headers=auth(key)).json()
    report = client.get(f"/v1/runs/{run_id}/report", headers=auth(key))

    assert shown["status"] == "succeeded"
    assert shown["result"]["answer"] == {"kind": "number", "value": 350, "reason": None}
    assert report.status_code == 200 and report.headers["content-type"].startswith("text/html")
    assert "default-src 'none'" in report.headers["content-security-policy"]
    assert 'href="#q1-r1-c1"' in report.text and "Total?" in report.text


def test_a_report_waits_for_the_run_to_finish(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    dataset_id = ready_dataset(client, conn, key)
    run_id = client.post(
        "/v1/runs", headers=auth(key), json={"dataset_id": dataset_id, "question": "Total?"}
    ).json()["id"]

    assert client.get(f"/v1/runs/{run_id}/report", headers=auth(key)).status_code == 409


def test_trace_links_appear_only_when_an_operator_configures_them(
    client: TestClient, conn: psycopg.Connection, key: str, settings: ApiSettings
) -> None:
    dataset_id = ready_dataset(client, conn, key)
    run_id = client.post(
        "/v1/runs", headers=auth(key), json={"dataset_id": dataset_id, "question": "Total?"}
    ).json()["id"]
    queue = JobQueue(conn)
    while (job := queue.claim("w", lease_seconds=30)) is not None:
        if job.kind == "run":
            assert queue.add_trace(job.id, "w", "ab" * 16)

    assert client.get(f"/v1/runs/{run_id}", headers=auth(key)).json()["traces"] == []

    operator = TestClient(
        create_app(dataclasses.replace(settings, trace_ui_url="http://127.0.0.1:6006"))
    )
    assert operator.get(f"/v1/runs/{run_id}", headers=auth(key)).json()["traces"] == [
        {"attempt": 1, "url": f"http://127.0.0.1:6006/redirects/traces/{'ab' * 16}"}
    ]


def ask(client: TestClient, key: str, dataset_id: str, question: str) -> str:
    response = client.post(
        "/v1/runs", headers=auth(key), json={"dataset_id": dataset_id, "question": question}
    )
    assert response.status_code == 202
    return response.json()["id"]


def test_runs_of_a_dataset_are_listed_newest_first_in_pages(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    first, other = ready_dataset(client, conn, key), ready_dataset(client, conn, key)
    asked = [ask(client, key, first, f"Question {n}?") for n in range(3)]
    ask(client, key, other, "Elsewhere?")

    page = client.get(
        "/v1/runs", headers=auth(key), params={"dataset_id": first, "limit": 2}
    ).json()

    assert [run["id"] for run in page["runs"]] == [asked[2], asked[1]]
    assert page["runs"][0]["question"] == "Question 2?"
    assert page["runs"][0]["status"] == "queued"
    assert {"as_of", "created_at"} <= set(page["runs"][0])
    rest = client.get(
        "/v1/runs",
        headers=auth(key),
        params={"dataset_id": first, "limit": 2, "before": page["next_before"]},
    ).json()
    assert [run["id"] for run in rest["runs"]] == [asked[0]]
    assert rest["next_before"] is None


# Isolation


@pytest.mark.security
def test_a_workspace_cannot_see_or_use_another_workspaces_data(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    dataset_id = ready_dataset(client, conn, key)
    run_id = client.post(
        "/v1/runs", headers=auth(key), json={"dataset_id": dataset_id, "question": "Total?"}
    ).json()["id"]
    intruder = auth(create_key(conn, create_workspace(conn, "intruder")))

    assert client.get(f"/v1/datasets/{dataset_id}", headers=intruder).status_code == 404
    assert client.get("/v1/datasets", headers=intruder).json() == {"datasets": []}
    assert (
        client.post(f"/v1/datasets/{dataset_id}/approve", headers=intruder, json={}).status_code
        == 404
    )
    assert (
        client.post(
            "/v1/runs", headers=intruder, json={"dataset_id": dataset_id, "question": "x"}
        ).status_code
        == 404
    )
    assert client.get(f"/v1/runs/{run_id}", headers=intruder).status_code == 404
    assert client.get(f"/v1/runs/{run_id}/report", headers=intruder).status_code == 404
    listed = client.get("/v1/runs", headers=intruder, params={"dataset_id": dataset_id})
    assert listed.status_code == 404


@pytest.mark.security
def test_a_dataset_job_id_is_not_a_run(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    upload(client, key)
    ingest = JobQueue(conn).claim("w", lease_seconds=30)
    assert ingest is not None

    assert client.get(f"/v1/runs/{ingest.id}", headers=auth(key)).status_code == 404


def test_malformed_ids_are_not_found(client: TestClient, key: str) -> None:
    assert client.get("/v1/datasets/not-a-uuid", headers=auth(key)).status_code == 404
    assert client.get("/v1/runs/../../etc", headers=auth(key)).status_code == 404


# Progress events


def stream_events(
    client: TestClient, run_id: str, key: str, **headers: str
) -> list[tuple[str, str, dict]]:
    """(id, event, data) for each event of the stream, read until the server ends it."""
    found: list[tuple[str, str, dict]] = []
    with client.stream(
        "GET", f"/v1/runs/{run_id}/events", headers={**auth(key), **headers}
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        current: dict[str, str] = {}
        for line in response.iter_lines():
            if line.startswith(":"):
                continue
            if not line:
                if current:
                    found.append(
                        (
                            current.get("id", ""),
                            current.get("event", ""),
                            json.loads(current.get("data", "{}")),
                        )
                    )
                current = {}
                continue
            field, _, value = line.partition(": ")
            current[field] = value
    return found


def queued_run(client: TestClient, conn: psycopg.Connection, key: str) -> tuple[str, UUID]:
    dataset_id = ready_dataset(client, conn, key)
    run_id = client.post(
        "/v1/runs", headers=auth(key), json={"dataset_id": dataset_id, "question": "Total?"}
    ).json()["id"]
    return run_id, UUID(run_id)


def finish(conn: psycopg.Connection) -> None:
    queue = JobQueue(conn)
    while (job := queue.claim("w", lease_seconds=30)) is not None:
        queue.complete(job.id, "w", {})


def test_events_stream_in_order_and_end_with_the_run_status(
    client: TestClient, conn: psycopg.Connection, key: str, workspace: UUID
) -> None:
    run_id, job_id = queued_run(client, conn, key)
    events = RunEvents(conn)
    events.append(job_id, workspace, {"type": "plan", "steps": ["sum"]})
    events.append(job_id, workspace, {"type": "done", "stop_reason": "answered"})
    finish(conn)

    received = stream_events(client, run_id, key)

    assert [e[1] for e in received] == ["plan", "done", "end"]
    assert received[0][2] == {"type": "plan", "steps": ["sum"]}
    assert received[-1][2] == {"status": "succeeded"}


def test_a_reconnecting_client_gets_only_the_events_it_missed(
    client: TestClient, conn: psycopg.Connection, key: str, workspace: UUID
) -> None:
    run_id, job_id = queued_run(client, conn, key)
    events = RunEvents(conn)
    for step in ("plan", "turn", "tool"):
        events.append(job_id, workspace, {"type": step})
    finish(conn)
    first = stream_events(client, run_id, key)

    again = stream_events(client, run_id, key, **{"Last-Event-ID": first[0][0]})

    assert [e[1] for e in again] == ["turn", "tool", "end"]


def test_events_arrive_while_the_run_is_still_going(
    client: TestClient, conn: psycopg.Connection, key: str, workspace: UUID, schema: str
) -> None:
    run_id, job_id = queued_run(client, conn, key)

    def later() -> None:
        assert POSTGRES_URL is not None
        time.sleep(0.6)
        with connect(POSTGRES_URL, schema=schema) as other:
            RunEvents(other).append(job_id, workspace, {"type": "done", "stop_reason": "answered"})
            finish(other)

    worker = threading.Thread(target=later)
    worker.start()
    received = stream_events(client, run_id, key)
    worker.join()

    assert [e[1] for e in received] == ["done", "end"]


@pytest.mark.security
def test_another_workspace_cannot_stream_a_runs_events(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    run_id, _ = queued_run(client, conn, key)
    intruder = auth(create_key(conn, create_workspace(conn, "intruder")))

    assert client.get(f"/v1/runs/{run_id}/events", headers=intruder).status_code == 404


def test_a_queued_run_is_cancelled_at_once_and_logged(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    dataset_id = ready_dataset(client, conn, key)
    run_id = ask(client, key, dataset_id, "Total?")

    first = client.post(f"/v1/runs/{run_id}/cancel", headers=auth(key))
    again = client.post(f"/v1/runs/{run_id}/cancel", headers=auth(key))

    assert (first.status_code, first.json()) == (202, {"id": run_id, "status": "cancelled"})
    assert (again.status_code, again.json()["status"]) == (202, "cancelled")
    shown = client.get(f"/v1/runs/{run_id}", headers=auth(key)).json()
    assert shown["status"] == "cancelled" and shown["cancel_requested"] is True
    assert audit_actions(conn).count("run.cancel") == 2


def test_a_running_run_is_asked_to_stop(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    dataset_id = ready_dataset(client, conn, key)
    run_id = ask(client, key, dataset_id, "Total?")
    queue = JobQueue(conn)
    while (job := queue.claim("w", lease_seconds=30)) is not None and str(job.id) != run_id:
        queue.complete(job.id, "w", {})

    response = client.post(f"/v1/runs/{run_id}/cancel", headers=auth(key))

    assert (response.status_code, response.json()["status"]) == (202, "cancelling")
    shown = client.get(f"/v1/runs/{run_id}", headers=auth(key)).json()
    assert shown["status"] == "running" and shown["cancel_requested"] is True


def test_a_finished_run_cannot_be_cancelled_and_others_cannot_see_it(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    dataset_id = ready_dataset(client, conn, key)
    run_id = ask(client, key, dataset_id, "Total?")
    queue = JobQueue(conn)
    while (job := queue.claim("w", lease_seconds=30)) is not None:
        queue.complete(job.id, "w", {})
    intruder = auth(create_key(conn, create_workspace(conn, "intruder")))

    assert client.post(f"/v1/runs/{run_id}/cancel", headers=auth(key)).status_code == 409
    assert client.post(f"/v1/runs/{run_id}/cancel", headers=intruder).status_code == 404
    assert client.get(f"/v1/runs/{run_id}", headers=auth(key)).json()["cancel_requested"] is False


def test_the_event_stream_of_a_cancelled_run_ends(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    run_id, _ = queued_run(client, conn, key)
    client.post(f"/v1/runs/{run_id}/cancel", headers=auth(key))

    received = stream_events(client, run_id, key)

    assert received[-1][1:] == ("end", {"status": "cancelled"})


def answered_run(client: TestClient, conn: psycopg.Connection, key: str) -> str:
    dataset_id = ready_dataset(client, conn, key)
    run_id = ask(client, key, dataset_id, "Total?")
    result = AgentResult(answer=AgentAnswer("number", 350))
    queue = JobQueue(conn)
    while (job := queue.claim("w", lease_seconds=30)) is not None:
        queue.complete(job.id, "w", result_to_json(result) if job.kind == "run" else {})
    return run_id


def test_a_member_rates_a_run_and_can_take_it_back(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    run_id = answered_run(client, conn, key)
    body = {"rating": "down", "reasons": ["wrong_number"], "note": "June is missing"}

    rated = client.put(f"/v1/runs/{run_id}/feedback", headers=auth(key), json=body)

    assert rated.status_code == 200
    assert rated.json() == {
        "rating": "down",
        "reasons": ["wrong_number"],
        "note": "June is missing",
    }
    shown = client.get(f"/v1/runs/{run_id}", headers=auth(key)).json()
    assert shown["feedback"] == rated.json()
    assert client.delete(f"/v1/runs/{run_id}/feedback", headers=auth(key)).status_code == 204
    assert client.get(f"/v1/runs/{run_id}", headers=auth(key)).json()["feedback"] is None
    rows = conn.execute(
        "SELECT detail FROM audit_log WHERE action = 'run.feedback' ORDER BY created_at"
    ).fetchall()
    assert [row[0] for row in rows] == [{"rating": "down"}, {"rating": None}]


def test_feedback_needs_a_finished_run_of_the_workspace_and_a_short_note(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    run_id = answered_run(client, conn, key)
    dataset_id = ready_dataset(client, conn, key)
    queued = ask(client, key, dataset_id, "Total?")
    intruder = auth(create_key(conn, create_workspace(conn, "intruder")))
    up = {"rating": "up"}

    assert client.put(f"/v1/runs/{queued}/feedback", headers=auth(key), json=up).status_code == 409
    assert client.put(f"/v1/runs/{run_id}/feedback", headers=intruder, json=up).status_code == 404
    too_long = {"rating": "down", "note": "x" * 1001}
    assert (
        client.put(f"/v1/runs/{run_id}/feedback", headers=auth(key), json=too_long).status_code
        == 422
    )
    unknown = {"rating": "down", "reasons": ["rude"]}
    assert (
        client.put(f"/v1/runs/{run_id}/feedback", headers=auth(key), json=unknown).status_code
        == 422
    )


def test_a_note_with_a_nul_character_is_refused_not_a_server_error(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    run_id = answered_run(client, conn, key)

    response = client.put(
        f"/v1/runs/{run_id}/feedback", headers=auth(key), json={"rating": "down", "note": "a\x00b"}
    )

    assert response.status_code == 422


def test_removing_a_rating_needs_a_finished_run_and_logs_only_a_real_change(
    client: TestClient, conn: psycopg.Connection, key: str
) -> None:
    run_id = answered_run(client, conn, key)
    dataset_id = ready_dataset(client, conn, key)
    queued = ask(client, key, dataset_id, "Total?")

    assert client.delete(f"/v1/runs/{queued}/feedback", headers=auth(key)).status_code == 409
    assert client.delete(f"/v1/runs/{run_id}/feedback", headers=auth(key)).status_code == 204

    assert "run.feedback" not in audit_actions(conn)
