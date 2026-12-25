"""DataMate eval adapter and runner, on a small synthetic shop."""

import argparse
import json
import sqlite3
from pathlib import Path

import pytest

from da_agent.agent.answer import AgentAnswer, AgentResult
from da_agent.llm.client import CostLedger, LLMClient, Route
from da_agent.llm.replay import Cassette, record_routes, replay_routes
from da_agent.llm.types import LLMRequest, LLMResponse, PermanentLLMError, ToolCall, Usage
from eval.datamate.adapter import (
    ShopContext,
    UnsupportedShopError,
    agent_rulebook,
    open_shop,
    rulebook_documents,
    to_submission,
)
from eval.datamate.run import (
    RunConfig,
    apply_question_text,
    eval_routes,
    load_metrics,
    run_questions,
    score_run,
    select_questions,
)

CANARY = "ANSWER-CANARY-7731"


class ScriptedAdapter:
    provider = "fake"

    def __init__(self, script: list) -> None:
        self.script = list(script)
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        self.requests.append(request.model_copy(deep=True))
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def answer(value: int) -> LLMResponse:
    call = ToolCall(
        id="c", name="submit_answer", arguments={"kind": "number", "value_json": str(value)}
    )
    return LLMResponse(tool_calls=[call], usage=Usage(input_tokens=40, output_tokens=10))


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    root = tmp_path / "train"
    shop = root / "data" / "biz_1"
    shop.mkdir(parents=True)
    (root / "data" / "biz_2").mkdir()
    (root / "data" / "biz_2" / "sales.xlsx").write_bytes(b"not used")
    (root / "data" / "biz_2" / "README.md").write_text("Shop 2", encoding="utf-8")
    (root / "data" / "biz_9").mkdir()
    (root / "rulebook.md").write_text("Revenue rule", encoding="utf-8")
    (root / "calendar.csv").write_text("date,holiday\n2026-01-01,New Year\n", encoding="utf-8")
    (shop / "README.md").write_text("Shop 1 notes", encoding="utf-8")
    connection = sqlite3.connect(shop / "pos.sqlite")
    connection.execute("CREATE TABLE khach_hang (TenGoi TEXT, cccd TEXT, SoDienThoai TEXT)")
    connection.execute("INSERT INTO khach_hang VALUES ('An', 'SECRET-ID', 'SECRET-PHONE')")
    connection.commit()
    connection.close()
    questions = [
        {"id": "q1", "business_id": "biz_1", "question": "One?", "as_of_date": "2026-01-02"},
        {"id": "q2", "business_id": "biz_1", "question": "Two?", "as_of_date": "2026-01-03"},
        {"id": "q3", "business_id": "biz_2", "question": "Three?", "as_of_date": "2026-01-04"},
        {"id": "q9", "business_id": "biz_9", "question": "Held out?", "as_of_date": "2026-01-05"},
    ]
    (root / "questions.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in questions), encoding="utf-8"
    )
    truths = [
        {"id": "q1", "type": "number", "answer": 1, "alias": [CANARY]},
        {"id": "q2", "type": "number", "answer": 2, "alias": [CANARY]},
    ]
    (root / "answers.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in truths), encoding="utf-8"
    )
    return root


@pytest.fixture
def splits(tmp_path: Path) -> Path:
    path = tmp_path / "splits.json"
    path.write_text(
        json.dumps(
            {
                "seed": 7,
                "dev_shops": ["biz_1", "biz_2"],
                "holdout_shops": ["biz_9"],
                "question_sets": {
                    "good": ["q1", "q2"],
                    "mixed": ["q1", "q3"],
                    "leaky": ["q1", "q9"],
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def make_llm(script: list) -> tuple[LLMClient, CostLedger, ScriptedAdapter]:
    adapter = ScriptedAdapter(script)
    ledger = CostLedger()
    client = LLMClient([Route(adapter, "m")], ledger, sleep=lambda _: None, max_retries=0)
    return client, ledger, adapter


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize(
    ("kind", "value", "expected_type"),
    [
        ("number", 5, "number"),
        ("percent", 1.5, "percent"),
        ("date", "2026-01-01", "date"),
        ("boolean", True, "boolean"),
        ("text", "An", "string"),
        ("list", [1], "list"),
        ("table", {"columns": ["a"], "rows": [[1]]}, "table"),
    ],
)
def test_to_submission_maps_answer_kinds(kind: str, value: object, expected_type: str) -> None:
    result = AgentResult(answer=AgentAnswer(kind=kind, value=value))

    assert to_submission("q1", result) == {"id": "q1", "type": expected_type, "answer": value}


def test_to_submission_maps_unanswerable_with_a_string_reason() -> None:
    result = AgentResult(answer=AgentAnswer(kind="unanswerable", reason="No data"))

    assert to_submission("q1", result) == {
        "id": "q1",
        "type": "unanswerable",
        "reason": "No data",
    }


def test_to_submission_omits_a_missing_reason() -> None:
    result = AgentResult(answer=AgentAnswer(kind="unanswerable"))

    assert to_submission("q1", result) == {"id": "q1", "type": "unanswerable"}


def test_to_submission_abstains_without_an_answer() -> None:
    result = AgentResult(stop_reason="iteration_limit")

    assert to_submission("q1", result) == {"id": "q1", "type": "abstain"}


def test_open_shop_provides_documents_calendar_and_hides_personal_data(data_dir: Path) -> None:
    shop = open_shop(data_dir, "biz_1")

    names = {document.name for document in shop.documents}
    assert names == {"rulebook.md", "rulebook-topics.md", "README.md"}
    assert shop.dataset.query("SELECT holiday FROM calendar").rows == [["New Year"]]
    columns = {c.name for table in shop.dataset.describe() for c in table.columns}
    assert "TenGoi" in columns
    assert "cccd" not in columns
    assert "SoDienThoai" not in columns


def test_open_shop_rejects_shops_without_a_sqlite_file(data_dir: Path) -> None:
    with pytest.raises(UnsupportedShopError, match="biz_2"):
        open_shop(data_dir, "biz_2")


def test_select_questions_filters_by_set_and_limit(data_dir: Path, splits: Path) -> None:
    assert [q["id"] for q in select_questions(data_dir, splits, "good")] == ["q1", "q2"]
    assert [q["id"] for q in select_questions(data_dir, splits, "good", limit=1)] == ["q1"]


def test_select_questions_refuses_holdout_shops(data_dir: Path, splits: Path) -> None:
    with pytest.raises(ValueError, match="holdout"):
        select_questions(data_dir, splits, "leaky")


def test_run_writes_submission_results_and_metrics(data_dir: Path, tmp_path: Path) -> None:
    output = tmp_path / "out"
    llm, ledger, _ = make_llm([answer(1), answer(99)])
    questions = read_jsonl(data_dir / "questions.jsonl")[:2]

    metrics = run_questions(questions, data_dir, llm, ledger, RunConfig(output))

    assert read_jsonl(output / "submission.jsonl") == [
        {"id": "q1", "type": "number", "answer": 1},
        {"id": "q2", "type": "number", "answer": 99},
    ]
    results = read_jsonl(output / "results.jsonl")
    assert results[0]["id"] == "q1"
    assert results[0]["stop_reason"] == "answered"
    assert results[0]["total_tokens"] == 50
    assert "latency_seconds" in results[0]
    assert metrics["attempted"] == 2
    assert metrics["total_tokens"] == 100
    assert metrics["cost_usd"] == 0
    assert metrics["stop_reasons"] == {"answered": 2}
    assert json.loads((output / "metrics.json").read_text(encoding="utf-8")) == metrics


def test_run_scores_in_a_separate_step_through_the_scorer(
    data_dir: Path, splits: Path, tmp_path: Path
) -> None:
    output = tmp_path / "out"
    llm, ledger, _ = make_llm([answer(1), answer(99)])
    questions = select_questions(data_dir, splits, "good")
    run_questions(questions, data_dir, llm, ledger, RunConfig(output))

    summary = score_run(data_dir / "answers.jsonl", output, splits, "good")

    assert (summary["correct"], summary["wrong"], summary["score"]) == (1, 1, 0)
    assert json.loads((output / "score.json").read_text(encoding="utf-8")) == summary


def test_unsupported_shops_are_skipped_and_reported(
    data_dir: Path, splits: Path, tmp_path: Path
) -> None:
    llm, ledger, adapter = make_llm([answer(1)])
    questions = select_questions(data_dir, splits, "mixed")

    metrics = run_questions(questions, data_dir, llm, ledger, RunConfig(tmp_path / "out"))

    assert metrics["attempted"] == 1
    assert metrics["skipped_unsupported"] == ["q3"]
    assert len(adapter.requests) == 1


def test_a_run_that_opens_no_shop_fails_instead_of_scoring_zero(
    data_dir: Path, splits: Path, tmp_path: Path
) -> None:
    llm, ledger, _ = make_llm([])
    questions = select_questions(data_dir, splits, "good")

    def no_dataset(shop: str) -> ShopContext:
        raise UnsupportedShopError(f"{shop} has no prepared dataset")

    with pytest.raises(ValueError, match="no shop could be opened"):
        run_questions(
            questions, data_dir, llm, ledger, RunConfig(tmp_path / "out"), open_shop_fn=no_dataset
        )


def test_resume_skips_finished_questions(data_dir: Path, tmp_path: Path) -> None:
    output = tmp_path / "out"
    questions = read_jsonl(data_dir / "questions.jsonl")[:2]
    llm, ledger, _ = make_llm([answer(1)])
    run_questions(questions[:1], data_dir, llm, ledger, RunConfig(output))

    llm, ledger, adapter = make_llm([answer(2)])
    metrics = run_questions(questions, data_dir, llm, ledger, RunConfig(output))

    assert len(adapter.requests) == 1
    assert [row["id"] for row in read_jsonl(output / "submission.jsonl")] == ["q1", "q2"]
    assert metrics["attempted"] == 2
    assert metrics["total_tokens"] == 100


def test_total_token_limit_stops_the_run_with_a_clear_status(
    data_dir: Path, tmp_path: Path
) -> None:
    llm, ledger, adapter = make_llm([answer(1), answer(2)])
    questions = read_jsonl(data_dir / "questions.jsonl")[:2]

    metrics = run_questions(
        questions, data_dir, llm, ledger, RunConfig(tmp_path / "out", max_total_tokens=50)
    )

    assert metrics["stopped"] == "total_token_limit"
    assert metrics["attempted"] == 1
    assert len(adapter.requests) == 1


def test_question_budget_abstains_and_the_run_continues(data_dir: Path, tmp_path: Path) -> None:
    run_sql = LLMResponse(
        tool_calls=[ToolCall(id="c", name="run_sql", arguments={"sql": "SELECT 1"})],
        usage=Usage(input_tokens=40, output_tokens=10),
    )
    llm, ledger, _ = make_llm([run_sql, answer(2)])
    questions = read_jsonl(data_dir / "questions.jsonl")[:2]

    run_questions(
        questions, data_dir, llm, ledger, RunConfig(tmp_path / "out", max_tokens_per_question=50)
    )

    rows = read_jsonl(tmp_path / "out" / "submission.jsonl")
    assert rows[0] == {"id": "q1", "type": "abstain"}
    assert rows[1]["answer"] == 2


def test_tokens_of_failed_questions_count_toward_reports_and_limits(
    data_dir: Path, tmp_path: Path
) -> None:
    run_sql = LLMResponse(
        tool_calls=[ToolCall(id="c", name="run_sql", arguments={"sql": "SELECT 1"})],
        usage=Usage(input_tokens=40, output_tokens=10),
    )
    llm, ledger, adapter = make_llm([run_sql, PermanentLLMError("too large"), answer(2)])
    questions = read_jsonl(data_dir / "questions.jsonl")[:2]

    metrics = run_questions(
        questions, data_dir, llm, ledger, RunConfig(tmp_path / "out", max_total_tokens=50)
    )

    assert metrics["total_tokens"] == 50
    assert metrics["stopped"] == "total_token_limit"
    assert len(adapter.requests) == 2


def test_repeated_provider_failures_stop_the_run_and_stay_retryable(
    data_dir: Path, tmp_path: Path
) -> None:
    output = tmp_path / "out"
    llm, ledger, adapter = make_llm([PermanentLLMError("daily limit")] * 5)
    questions = read_jsonl(data_dir / "questions.jsonl")[:2]

    metrics = run_questions(
        questions, data_dir, llm, ledger, RunConfig(output, max_consecutive_failures=1)
    )

    assert metrics["stopped"] == "provider_failures"
    assert metrics["failed"] == ["q1"]
    assert "daily limit" in metrics["failure_details"]["q1"]
    assert len(adapter.requests) == 1
    # Failed questions are not written, so a later run can retry them.
    assert not (output / "submission.jsonl").exists() or not read_jsonl(output / "submission.jsonl")


@pytest.mark.security
def test_answers_and_personal_data_never_reach_the_model(data_dir: Path, tmp_path: Path) -> None:
    describe = LLMResponse(tool_calls=[ToolCall(id="d", name="describe_dataset")])
    llm, ledger, adapter = make_llm([describe, answer(1)])
    questions = read_jsonl(data_dir / "questions.jsonl")[:1]

    run_questions(questions, data_dir, llm, ledger, RunConfig(tmp_path / "out"))

    sent = " ".join(request.model_dump_json() for request in adapter.requests)
    assert CANARY not in sent
    assert "SECRET" not in sent
    assert "cccd" not in sent


@pytest.mark.security
def test_a_run_works_with_no_answers_file_present(data_dir: Path, tmp_path: Path) -> None:
    (data_dir / "answers.jsonl").unlink()
    llm, ledger, _ = make_llm([answer(1)])
    questions = read_jsonl(data_dir / "questions.jsonl")[:1]

    metrics = run_questions(questions, data_dir, llm, ledger, RunConfig(tmp_path / "out"))

    assert metrics["attempted"] == 1


RULEBOOK = """\
## 7. Không trả lời được
Nộp `{"type": "unanswerable", "reason": "…"}`.
- Không có dữ liệu khác với bằng 0.

Trường `reason` không bắt buộc và không chấm tự động. Nếu có, `reason` phải là chuỗi.

## 9. Đáp án và chấm điểm
Mỗi dòng `submission.jsonl`: `{"id": "..."}`. Đúng **+1**, sai **\u22121**.

**Mỗi type có một format duy nhất; sai format là sai.** Tiền là số nguyên VND.
- **Làm tròn:** tiền ra số lẻ làm tròn về đồng.
"""


def test_agent_rulebook_drops_submission_and_scoring_mechanics() -> None:
    trimmed = agent_rulebook(RULEBOOK)

    assert "submission.jsonl" not in trimmed
    assert "+1" not in trimmed
    assert "chấm tự động" not in trimmed


def test_agent_rulebook_keeps_rules_that_shape_the_answer() -> None:
    trimmed = agent_rulebook(RULEBOOK)

    for rule in ("Không có dữ liệu khác với bằng 0", "Tiền là số nguyên VND", "Làm tròn"):
        assert rule in trimmed


TOPIC_RULEBOOK = """\
# Rulebook
Today is as_of_date.

## 1. Đơn hàng và doanh thu
Doanh thu không tính đơn huỷ.

## 7. Không trả lời được
Không có dữ liệu khác với bằng 0.

## 9. Đáp án và chấm điểm
Tiền là số nguyên VND.
"""


def test_rulebook_keeps_answer_rules_inline_and_topics_on_demand() -> None:
    inline, topics = rulebook_documents(TOPIC_RULEBOOK)

    assert not inline.on_demand
    assert topics.on_demand
    for rule in ("Today is as_of_date", "khác với bằng 0", "số nguyên VND"):
        assert rule in inline.text
    assert "Doanh thu không tính đơn huỷ" in topics.text
    assert "Doanh thu không tính đơn huỷ" not in inline.text


def test_holdout_set_is_refused_without_the_explicit_flag(data_dir: Path, splits: Path) -> None:
    with pytest.raises(ValueError, match="holdout"):
        select_questions(data_dir, splits, "holdout")


def test_holdout_set_samples_only_holdout_questions_when_asked(
    data_dir: Path, splits: Path
) -> None:
    questions = select_questions(data_dir, splits, "holdout", holdout=True)

    assert [q["id"] for q in questions] == ["q9"]


def test_holdout_flag_does_not_open_holdout_shops_to_dev_sets(data_dir: Path, splits: Path) -> None:
    with pytest.raises(ValueError, match="holdout"):
        select_questions(data_dir, splits, "leaky", holdout=True)


def test_holdout_run_is_scored_on_the_same_sample(
    data_dir: Path, splits: Path, tmp_path: Path
) -> None:
    output = tmp_path / "run"
    output.mkdir()
    (output / "submission.jsonl").write_text(
        '{"id": "q9", "type": "number", "answer": 9}\n', encoding="utf-8"
    )
    answers = tmp_path / "answers.jsonl"
    answers.write_text(
        '{"id": "q9", "type": "number", "answer": 9, "alias": []}\n'
        '{"id": "q1", "type": "number", "answer": 1, "alias": []}\n',
        encoding="utf-8",
    )

    summary = score_run(
        answers, output, splits, "holdout", questions_path=data_dir / "questions.jsonl"
    )

    assert (summary["total"], summary["score"]) == (1, 1)


def test_prepare_selects_holdout_shops_only_when_asked(splits: Path) -> None:
    from eval.datamate.prepare import select_shops

    assert select_shops(splits, None, holdout=True) == ["biz_9"]
    with pytest.raises(ValueError, match="unknown"):
        select_shops(splits, ["biz_1"], holdout=True)


def test_prepare_refuses_holdout_and_unknown_shops(splits: Path) -> None:
    from eval.datamate.prepare import select_shops

    holdout = json.loads(splits.read_text(encoding="utf-8"))["holdout_shops"]
    with pytest.raises(ValueError, match="holdout"):
        select_shops(splits, [holdout[0]])
    with pytest.raises(ValueError, match="unknown"):
        select_shops(splits, ["biz_999"])


def test_prepare_takes_every_shop_of_another_split(splits: Path, tmp_path: Path) -> None:
    """A test split has its own shops, which the training splits file does not list."""
    from eval.datamate.prepare import shops_in

    for shop in ("dev_002", "dev_001"):
        (tmp_path / "data" / shop).mkdir(parents=True)
    (tmp_path / "data" / "notes.txt").write_text("not a shop", encoding="utf-8")

    assert shops_in(tmp_path, splits) == ["dev_001", "dev_002"]


def test_prepare_never_takes_training_holdout_shops_from_a_directory(
    splits: Path, tmp_path: Path
) -> None:
    from eval.datamate.prepare import shops_in

    holdout = json.loads(splits.read_text(encoding="utf-8"))["holdout_shops"]
    (tmp_path / "data" / holdout[0]).mkdir(parents=True)
    with pytest.raises(ValueError, match="holdout"):
        shops_in(tmp_path, splits)


def test_uploads_leave_out_windows_download_markers(tmp_path: Path) -> None:
    from eval.ingestion.prepare import copy_upload

    source = tmp_path / "shop"
    source.mkdir()
    (source / "Sales.xlsx").write_bytes(b"x")
    (source / "Sales.xlsx:Zone.Identifier").write_text("[ZoneTransfer]", encoding="utf-8")

    copy_upload(source, tmp_path / "upload")

    assert sorted(p.name for p in (tmp_path / "upload").iterdir()) == ["Sales.xlsx"]


def test_prepare_describes_shops_with_the_rulebook_file_conventions(tmp_path: Path) -> None:
    from eval.datamate.prepare import file_conventions

    (tmp_path / "rulebook.md").write_text(
        "# R\n\n## 7. Khác\nx\n\n## 8. Cách ghi trong file\nÔ để trống: giống dòng đầu nhóm.\n"
        "\n## 9. Đáp án\ny\n",
        encoding="utf-8",
    )

    text = file_conventions(tmp_path)

    assert "giống dòng đầu nhóm" in text
    assert "Đáp án" not in text


def test_the_calendar_travels_with_each_upload_and_gets_typed_columns(tmp_path: Path) -> None:
    from da_agent.ingestion.spec import DatasetSpec, TableSpec
    from eval.datamate.prepare import with_calendar
    from eval.ingestion.prepare import copy_upload

    source = tmp_path / "shop"
    source.mkdir()
    (source / "sales.csv").write_text("a\n1\n", encoding="utf-8")
    calendar = tmp_path / "calendar.csv"
    calendar.write_text("date,holiday\n2026-01-01,New Year\n", encoding="utf-8")

    copy_upload(source, tmp_path / "upload", extra_files=[calendar])
    spec = with_calendar(DatasetSpec(tables=[TableSpec(source="sales", name="sales")]))

    assert sorted(p.name for p in (tmp_path / "upload").iterdir()) == ["calendar.csv", "sales.csv"]
    [table] = [t for t in spec.tables if t.source == "calendar"]
    assert {c.name: c.type for c in table.columns}["date"] == "date"
    assert with_calendar(spec) == spec


def test_a_prepared_shop_queries_its_clean_dataset_through_the_runner(
    data_dir: Path, tmp_path: Path
) -> None:
    from da_agent.ingestion.build import BuildReport, ColumnBuild, TableBuild
    from da_agent.runner.runner import SqlResult
    from eval.datamate.adapter import open_prepared_shop

    datasets = tmp_path / "datasets"
    (datasets / "biz_1").mkdir(parents=True)
    report = BuildReport(
        tables=[TableBuild(name="sales", source="s", rows=3,
                           columns=[ColumnBuild(name="amount", source="Tiền", type="money")])]
    )  # fmt: skip
    (datasets / "biz_1" / "build_report.json").write_text(report.model_dump_json(), "utf-8")

    class FakeRunner:
        def __init__(self) -> None:
            self.requests: list = []

        def query(self, request):
            self.requests.append(request)
            return SqlResult(status="ok", columns=["n"], rows=[[3]])

    runner = FakeRunner()
    shop = open_prepared_shop(data_dir, "biz_1", datasets, runner)

    assert {d.name for d in shop.documents} == {"rulebook.md", "rulebook-topics.md", "README.md"}
    assert [t.name for t in shop.dataset.describe()] == ["sales"]
    assert shop.dataset.query("SELECT count(*) AS n FROM sales").rows == [[3]]
    assert runner.requests[0].dataset_id == "biz_1"
    with pytest.raises(UnsupportedShopError, match="biz_2"):
        open_prepared_shop(data_dir, "biz_2", datasets, runner)


def test_run_opens_shops_with_the_given_opener(data_dir: Path, tmp_path: Path) -> None:
    llm, ledger, _ = make_llm([answer(1)])
    questions = read_jsonl(data_dir / "questions.jsonl")
    opened: list[str] = []

    def opener(shop: str):
        opened.append(shop)
        if shop != "biz_1":
            raise UnsupportedShopError(shop)
        return open_shop(data_dir, shop)

    metrics = run_questions(
        questions[:1] + questions[2:3], data_dir, llm, ledger, RunConfig(tmp_path / "out"),
        open_shop_fn=opener,
    )  # fmt: skip

    assert opened == ["biz_1", "biz_2"]
    assert metrics["attempted"] == 1 and metrics["skipped_unsupported"] == ["q3"]


def test_select_questions_can_keep_only_some_shops(data_dir: Path, splits: Path) -> None:
    assert select_questions(data_dir, splits, "good", shops=["biz_2"]) == []
    assert [q["id"] for q in select_questions(data_dir, splits, "good", shops=["biz_1"])] == [
        "q1",
        "q2",
    ]


def test_results_keep_tool_errors_for_later_diagnosis(data_dir: Path, tmp_path: Path) -> None:
    output = tmp_path / "out"
    bad_sql = LLMResponse(
        tool_calls=[ToolCall(id="c1", name="run_sql", arguments={"sql": "SELECT nope FROM x"})],
        usage=Usage(input_tokens=10, output_tokens=5),
    )
    llm, ledger, _ = make_llm([bad_sql, answer(1)])
    questions = read_jsonl(data_dir / "questions.jsonl")[:1]

    run_questions(questions, data_dir, llm, ledger, RunConfig(output))

    [row] = read_jsonl(output / "results.jsonl")
    assert row["failed_tools"] == 1
    assert len(row["errors"]) == 1
    assert "nope" in row["errors"][0] or "x" in row["errors"][0]


def test_the_graph_agent_plans_queries_and_answers(data_dir: Path, tmp_path: Path) -> None:
    def tool(name: str, arguments: dict) -> LLMResponse:
        call = ToolCall(id=f"c_{name}", name=name, arguments=arguments)
        return LLMResponse(tool_calls=[call], usage=Usage(input_tokens=40, output_tokens=10))

    script = [
        tool("submit_plan", {"steps": ["count"]}),
        tool("run_sql", {"sql": "SELECT count(*) AS n FROM khach_hang"}),
        answer(1),
    ]
    llm, ledger, adapter = make_llm(script)
    questions = read_jsonl(data_dir / "questions.jsonl")[:1]

    metrics = run_questions(
        questions, data_dir, llm, ledger, RunConfig(tmp_path / "out", agent="graph")
    )

    assert metrics["stop_reasons"] == {"answered": 1}
    assert read_jsonl(tmp_path / "out" / "submission.jsonl")[0]["answer"] == 1
    assert [tool.name for tool in adapter.requests[0].tools] == ["submit_plan"]


def test_graph_runs_keep_threads_apart_across_output_dirs() -> None:
    from eval.datamate.run import thread_id

    assert thread_id(Path("eval/reports/a"), "q1") != thread_id(Path("eval/reports/b"), "q1")


def test_graph_runs_can_write_a_report_per_question_with_charts(
    data_dir: Path, tmp_path: Path
) -> None:
    def tool(name: str, arguments: dict) -> LLMResponse:
        call = ToolCall(id=f"c_{name}", name=name, arguments=arguments)
        return LLMResponse(tool_calls=[call], usage=Usage(input_tokens=40, output_tokens=10))

    script = [
        tool("submit_plan", {"steps": ["count"]}),
        tool("run_sql", {"sql": "SELECT count(*) AS n FROM khach_hang"}),
        answer(1),
    ]
    llm, ledger, adapter = make_llm(script)
    questions = read_jsonl(data_dir / "questions.jsonl")[:1]
    config = RunConfig(tmp_path / "out", agent="graph", reports=True)

    run_questions(questions, data_dir, llm, ledger, config)

    page = (tmp_path / "out" / "reports" / "q1.html").read_text(encoding="utf-8")
    assert 'href="#q1-r1-c1"' in page
    assert "make_chart" in [tool.name for tool in adapter.requests[1].tools]


def test_reports_need_the_graph_agent(data_dir: Path, tmp_path: Path) -> None:
    llm, ledger, _ = make_llm([])

    with pytest.raises(ValueError, match="graph"):
        run_questions([], data_dir, llm, ledger, RunConfig(tmp_path / "out", reports=True))


class ConcurrentAdapter:
    """Answers each question with its number, and fails unless `parties` calls overlap, which
    proves the questions run at the same time."""

    provider = "fake"

    def __init__(self, parties: int) -> None:
        import threading

        self.barrier = threading.Barrier(parties, timeout=5)
        self.calls = 0

    def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        self.calls += 1
        self.barrier.wait()
        text = " ".join(message.content or "" for message in request.messages)
        value = 1 if "One?" in text else 2
        return answer(value)


def test_workers_run_questions_at_the_same_time_and_answer_each_once(
    data_dir: Path, tmp_path: Path
) -> None:
    """A local GPU serves many requests at once; one at a time wastes it."""
    output = tmp_path / "out"
    adapter = ConcurrentAdapter(parties=2)
    ledger = CostLedger()
    llm = LLMClient([Route(adapter, "m")], ledger, sleep=lambda _: None, max_retries=0)
    questions = read_jsonl(data_dir / "questions.jsonl")[:2]

    metrics = run_questions(
        questions, data_dir, llm, ledger, RunConfig(output, workers=2),
        open_shop_fn=lambda shop: open_shop(data_dir, shop),
    )  # fmt: skip

    rows = sorted(read_jsonl(output / "submission.jsonl"), key=lambda row: row["id"])
    assert rows == [
        {"id": "q1", "type": "number", "answer": 1},
        {"id": "q2", "type": "number", "answer": 2},
    ]
    assert metrics["attempted"] == 2
    assert metrics["total_tokens"] == 100
    assert metrics["wall_seconds"] >= 0


def test_workers_open_each_shop_once(data_dir: Path, tmp_path: Path) -> None:
    adapter = ConcurrentAdapter(parties=2)
    ledger = CostLedger()
    llm = LLMClient([Route(adapter, "m")], ledger, sleep=lambda _: None, max_retries=0)
    opened: list[str] = []

    def opener(shop: str) -> ShopContext:
        opened.append(shop)
        return open_shop(data_dir, shop)

    questions = read_jsonl(data_dir / "questions.jsonl")[:2]
    run_questions(
        questions, data_dir, llm, ledger, RunConfig(tmp_path / "out", workers=2),
        open_shop_fn=opener,
    )  # fmt: skip

    assert opened == ["biz_1"]


def test_workers_need_prepared_datasets(data_dir: Path, tmp_path: Path) -> None:
    """The in-process SQLite baseline holds one connection, which threads cannot share."""
    llm, ledger, _ = make_llm([])
    questions = read_jsonl(data_dir / "questions.jsonl")[:2]
    with pytest.raises(ValueError, match="workers"):
        run_questions(questions, data_dir, llm, ledger, RunConfig(tmp_path / "out", workers=2))


def test_workers_stop_starting_questions_after_repeated_provider_failures(
    data_dir: Path, tmp_path: Path
) -> None:
    llm, ledger, adapter = make_llm([PermanentLLMError("server down")] * 5)
    questions = read_jsonl(data_dir / "questions.jsonl")[:2]

    metrics = run_questions(
        questions, data_dir, llm, ledger,
        RunConfig(tmp_path / "out", workers=1, max_consecutive_failures=1),
        open_shop_fn=lambda shop: open_shop(data_dir, shop),
    )  # fmt: skip

    assert metrics["stopped"] == "provider_failures"
    assert len(adapter.requests) == 1


def test_all_questions_of_another_split_run_without_a_question_set(tmp_path: Path) -> None:
    """A test split has its own questions, which the training splits file does not list."""
    from eval.datamate.run import all_questions

    root = tmp_path / "public"
    root.mkdir()
    rows = [
        {"id": "a", "business_id": "dev_001", "question": "?", "as_of_date": "2026-01-01"},
        {"id": "b", "business_id": "dev_002", "question": "?", "as_of_date": "2026-01-01"},
    ]
    (root / "questions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), "utf-8")
    splits_path = tmp_path / "splits.json"
    splits_path.write_text(json.dumps({"holdout_shops": ["biz_9"]}), encoding="utf-8")

    assert [row["id"] for row in all_questions(root, splits_path)] == ["a", "b"]
    assert [row["id"] for row in all_questions(root, splits_path, shops=["dev_002"])] == ["b"]
    assert [row["id"] for row in all_questions(root, splits_path, limit=1)] == ["a"]


def test_all_questions_refuses_training_holdout_shops(data_dir: Path, splits: Path) -> None:
    from eval.datamate.run import all_questions

    with pytest.raises(ValueError, match="holdout"):
        all_questions(data_dir, splits)


def test_the_manifest_is_written_into_metrics(data_dir: Path, tmp_path: Path) -> None:
    output = tmp_path / "out"
    llm, ledger, _ = make_llm([answer(1)])
    questions = read_jsonl(data_dir / "questions.jsonl")[:1]
    manifest = {"version": "abc123def456", "code": {"sha": "x", "dirty": True}}

    run_questions(questions, data_dir, llm, ledger, RunConfig(output, manifest=manifest))

    saved = json.loads((output / "metrics.json").read_text(encoding="utf-8"))
    assert saved["manifest"] == manifest


def test_graph_checkpoints_carry_the_manifest_version(data_dir: Path, tmp_path: Path) -> None:
    from langgraph.checkpoint.memory import InMemorySaver

    from da_agent.agent.checkpoints import checkpoint_version
    from eval.datamate.run import thread_id

    def tool(name: str, arguments: dict) -> LLMResponse:
        call = ToolCall(id=f"c_{name}", name=name, arguments=arguments)
        return LLMResponse(tool_calls=[call], usage=Usage(input_tokens=40, output_tokens=10))

    script = [
        tool("submit_plan", {"steps": ["count"]}),
        tool("run_sql", {"sql": "SELECT count(*) AS n FROM khach_hang"}),
        answer(1),
    ]
    llm, ledger, _ = make_llm(script)
    question = read_jsonl(data_dir / "questions.jsonl")[0]
    saver = InMemorySaver()
    output = tmp_path / "out"
    config = RunConfig(output, agent="graph", manifest={"version": "abc123def456"})

    run_questions([question], data_dir, llm, ledger, config, checkpointer=saver)

    assert checkpoint_version(saver, thread_id(output, question["id"])) == (True, "abc123def456")


def _manifest_args(
    metrics_file: Path | None, question_text: Path | None = None
) -> argparse.Namespace:
    return argparse.Namespace(
        max_tokens_per_question=60000, max_iterations=10, max_total_tokens=None,
        agent="graph", report=False, metrics_file=metrics_file, max_seconds=300.0,
        question_text=question_text,
    )  # fmt: skip


def test_the_eval_version_follows_metric_definitions_not_their_file_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from da_agent.llm.factory import build_routes
    from eval.datamate.run import eval_manifest

    monkeypatch.setattr("da_agent.manifest.REPO_ROOT", tmp_path / "no-git")
    monkeypatch.setenv("DA_AGENT_GIT_SHA", "abc")
    entry = {"shop": "s1", "name": "Revenue", "aliases": [], "source_id": "q1", "definition": {}}
    first, renamed, edited = tmp_path / "a.json", tmp_path / "b.json", tmp_path / "c.json"
    first.write_text(json.dumps([entry]))
    renamed.write_text(json.dumps([entry]))
    edited.write_text(json.dumps([{**entry, "name": "Sales"}]))
    routes = build_routes("ollama:m", {})

    version = eval_manifest(_manifest_args(first), routes)["version"]

    assert eval_manifest(_manifest_args(renamed), routes)["version"] == version
    assert eval_manifest(_manifest_args(edited), routes)["version"] != version
    assert eval_manifest(_manifest_args(None), routes)["version"] != version


def test_results_and_metrics_count_guard_signals_by_kind(data_dir: Path, tmp_path: Path) -> None:
    def tool(name: str, arguments: dict) -> LLMResponse:
        call = ToolCall(id=f"c_{name}", name=name, arguments=arguments)
        return LLMResponse(tool_calls=[call], usage=Usage(input_tokens=40, output_tokens=10))

    script = [
        tool("submit_plan", {"steps": ["count"]}),
        tool("run_sql", {"sql": "DELETE FROM khach_hang"}),
        tool("run_sql", {"sql": "SELECT count(*) AS n FROM khach_hang"}),
        answer(12345),
        answer(1),
    ]
    llm, ledger, _ = make_llm(script)
    questions = read_jsonl(data_dir / "questions.jsonl")[:1]

    metrics = run_questions(
        questions, data_dir, llm, ledger, RunConfig(tmp_path / "out", agent="graph")
    )

    [row] = read_jsonl(tmp_path / "out" / "results.jsonl")
    assert row["error_kinds"] == ["rejected"]
    assert row["verify_log"] == ["tracing", "passed"]
    assert metrics["tool_error_kinds"] == {"rejected": 1}
    assert metrics["verify_kinds"] == {"tracing": 1}
    assert (metrics["runs_repaired"], metrics["runs_saved_by_repair"]) == (1, 1)


# -- metric definitions in eval runs (docs/design/2026-11-15-metric-definitions.md) -------------

REVENUE = {
    "shop": "biz_1",
    "name": "Doanh thu",
    "aliases": ["dthu"],
    "source_id": "q2",
    "definition": {"table": "orders", "measure": 'SUM("total")', "filters": [], "facts": {}},
}


def test_metrics_reach_the_model_for_their_shop_only(data_dir: Path, tmp_path: Path) -> None:
    llm, ledger, adapter = make_llm([answer(1)])
    questions = [q for q in read_jsonl(data_dir / "questions.jsonl") if q["id"] == "q1"]
    other = REVENUE | {"shop": "biz_2", "name": "Order count", "aliases": []}
    config = RunConfig(tmp_path / "out", metrics=load_metrics([REVENUE, other]))

    run_questions(questions, data_dir, llm, ledger, config)

    sent = adapter.requests[0].model_dump_json()
    assert "Metric 1: Doanh thu (also: dthu)" in sent
    assert "Order count" not in sent


def test_a_metric_is_not_shown_to_the_question_it_was_saved_from(
    data_dir: Path, tmp_path: Path
) -> None:
    llm, ledger, adapter = make_llm([answer(2)])
    questions = [q for q in read_jsonl(data_dir / "questions.jsonl") if q["id"] == "q2"]

    run_questions(
        questions,
        data_dir,
        llm,
        ledger,
        RunConfig(tmp_path / "out", metrics=load_metrics([REVENUE])),
    )

    assert "Doanh thu" not in adapter.requests[0].model_dump_json()


def test_select_questions_keeps_only_the_given_ids(data_dir: Path, splits: Path) -> None:
    rows = select_questions(data_dir, splits, "good", ids=["q2", "q7"])
    assert [row["id"] for row in rows] == ["q2"]


def test_a_recorded_run_replays_to_the_same_answers_at_no_cost(
    data_dir: Path, tmp_path: Path
) -> None:
    questions = read_jsonl(data_dir / "questions.jsonl")[:2]
    first = tmp_path / "first"
    first.mkdir()
    adapter = ScriptedAdapter([answer(1), answer(99)])
    routes = record_routes([Route(adapter, "m")], first / "cassette.jsonl")
    ledger = CostLedger()
    run_questions(questions, data_dir, LLMClient(routes, ledger), ledger, RunConfig(first))

    second = tmp_path / "second"
    routes, cassette = eval_routes(
        "fake:m", {}, second, record=False, replay_dir=first, replay_miss="stop"
    )
    ledger = CostLedger()
    llm = LLMClient(routes, ledger)
    metrics = run_questions(questions, data_dir, llm, ledger, RunConfig(second, replay=cassette))

    assert {line["run"] for line in read_jsonl(first / "cassette.jsonl")} == {"q1", "q2"}
    assert read_jsonl(second / "submission.jsonl") == read_jsonl(first / "submission.jsonl")
    assert metrics["cost_usd"] == 0
    assert metrics["total_tokens"] == 100
    assert metrics["replay"]["hits"] == 2
    assert metrics["replay"]["misses"] == 0


def test_a_replay_miss_ends_the_question_and_is_counted(data_dir: Path, tmp_path: Path) -> None:
    first = tmp_path / "first"
    first.mkdir()
    (first / "cassette.jsonl").write_text("", encoding="utf-8")
    routes, cassette = eval_routes(
        "groq:m", {}, tmp_path / "second", record=False, replay_dir=first, replay_miss="stop"
    )
    ledger = CostLedger()
    questions = read_jsonl(data_dir / "questions.jsonl")[:2]

    metrics = run_questions(
        questions, data_dir, LLMClient(routes, ledger), ledger,
        RunConfig(tmp_path / "second", replay=cassette, max_consecutive_failures=1),
    )  # fmt: skip

    # Misses stay open for a later run, and never stop the run as provider failures would.
    assert metrics["failed"] == ["q1", "q2"]
    assert "replay miss" in metrics["failure_details"]["q1"]
    assert metrics["stopped"] is None
    assert metrics["replay"]["misses"] == 2


def test_recording_writes_a_cassette_in_the_output_folder(tmp_path: Path) -> None:
    routes, cassette = eval_routes(
        "groq:m", {"GROQ_API_KEY": "k"}, tmp_path, record=True, replay_dir=None, replay_miss="stop"
    )

    assert cassette is None
    assert routes[0].adapter.provider == "groq"
    assert type(routes[0].adapter).__name__ == "RecordingAdapter"


def test_a_replay_cannot_write_into_the_folder_it_reads(tmp_path: Path) -> None:
    (tmp_path / "cassette.jsonl").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="another output"):
        eval_routes("groq:m", {}, tmp_path, record=False, replay_dir=tmp_path, replay_miss="stop")


def test_a_replay_miss_behind_a_long_error_never_stops_the_run(
    data_dir: Path, tmp_path: Path
) -> None:
    empty = tmp_path / "cassette.jsonl"
    empty.write_text("", encoding="utf-8")
    cassette = Cassette.load(empty)
    long_error = ScriptedAdapter([PermanentLLMError("x" * 600)] * 2)
    routes = [Route(long_error, "m"), *replay_routes([("vllm", "b")], cassette)]
    ledger = CostLedger()
    questions = read_jsonl(data_dir / "questions.jsonl")[:2]

    metrics = run_questions(
        questions, data_dir, LLMClient(routes, ledger), ledger,
        RunConfig(tmp_path / "out", replay=cassette, max_consecutive_failures=1),
    )  # fmt: skip

    assert metrics["stopped"] is None
    assert metrics["failed"] == ["q1", "q2"]


def test_the_eval_client_limits_calls_from_the_environment_unless_replaying() -> None:
    from eval.datamate.run import eval_client

    env = {"DA_AGENT_ROUTE_LIMITS": '{"fake:m": {"rpm": 5}}', "DA_AGENT_BREAKER_FAILURES": "2"}
    routes = [Route(ScriptedAdapter([]), "m")]

    live = eval_client(routes, CostLedger(), env, record_content=False, replaying=False)
    replay = eval_client(routes, CostLedger(), env, record_content=False, replaying=True)
    plain = eval_client(routes, CostLedger(), {}, record_content=False, replaying=False)

    assert type(live._limiter).__name__ == "MemoryRateLimiter"
    assert replay._limiter is None
    assert plain._limiter is None
    assert live._breakers[0]._policy.failures == 2


def test_bad_eval_limits_are_refused(tmp_path: Path) -> None:
    from eval.datamate.run import eval_client

    with pytest.raises(ValueError, match="DA_AGENT_ROUTE_LIMITS"):
        eval_client([], CostLedger(), {"DA_AGENT_ROUTE_LIMITS": "{"}, record_content=False,
                    replaying=False)  # fmt: skip


def test_the_run_deadline_reaches_the_agent_and_the_manifest(
    data_dir: Path, tmp_path: Path
) -> None:
    from eval.datamate.run import eval_manifest

    llm, ledger, adapter = make_llm([answer(1)])
    questions = read_jsonl(data_dir / "questions.jsonl")[:1]

    run_questions(questions, data_dir, llm, ledger, RunConfig(tmp_path / "out", max_seconds=0.0))

    assert adapter.requests == []
    row = read_jsonl(tmp_path / "out" / "results.jsonl")[0]
    assert row["stop_reason"] == "deadline_exceeded"
    args = _manifest_args(None)
    args.max_seconds = 120.0
    manifest = eval_manifest(args, [Route(ScriptedAdapter([]), "m")])
    assert manifest["limits"]["agent"]["max_seconds"] == 120.0


def test_live_replay_misses_need_a_replay(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="--replay"):
        eval_routes("groq:m", {}, tmp_path, record=False, replay_dir=None, replay_miss="live")


def test_the_oneshot_baseline_runs_through_the_same_harness(data_dir: Path, tmp_path: Path) -> None:
    query = ToolCall(
        id="q", name="run_sql", arguments={"sql": "SELECT count(*) AS n FROM khach_hang"}
    )
    script = [
        LLMResponse(tool_calls=[query], usage=Usage(input_tokens=40, output_tokens=10)),
        answer(1),
    ]
    llm, ledger, adapter = make_llm(script)
    questions = read_jsonl(data_dir / "questions.jsonl")[:1]

    metrics = run_questions(
        questions, data_dir, llm, ledger, RunConfig(tmp_path / "out", agent="oneshot")
    )

    assert metrics["stop_reasons"] == {"answered": 1}
    assert read_jsonl(tmp_path / "out" / "submission.jsonl")[0]["answer"] == 1
    assert [[tool.name for tool in r.tools] for r in adapter.requests] == [
        ["run_sql"],
        ["submit_answer"],
    ]


def test_analysis_flag_needs_the_graph_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from eval.datamate import run as eval_run

    argv = ["run", "--data-dir", str(tmp_path), "--set", "smoke", "--routes", "groq:m",
            "--output-dir", str(tmp_path / "out"), "--max-total-tokens", "1",
            "--analysis"]  # fmt: skip
    monkeypatch.setattr("sys.argv", argv)

    with pytest.raises(SystemExit) as stop:
        eval_run.main()

    assert stop.value.code == 2
    assert "--agent graph" in capsys.readouterr().err


def _texts(path: Path, rows: list[dict]) -> Path:
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
    return path


def test_question_text_replaces_only_the_text_of_matching_ids(
    data_dir: Path, splits: Path, tmp_path: Path
) -> None:
    texts = _texts(tmp_path / "t.jsonl", [{"id": "q1", "question": "doanh thu", "raw": "x"}])
    questions = select_questions(data_dir, splits, "good")

    out = apply_question_text(questions, texts)

    assert [q["id"] for q in out] == ["q1", "q2"]
    assert out[0]["question"] == "doanh thu"
    assert {k: v for k, v in out[0].items() if k != "question"} == {
        k: v for k, v in questions[0].items() if k != "question"
    }
    assert out[1] == questions[1]
    assert questions[0]["question"] != "doanh thu"


def test_question_text_refuses_ids_outside_the_selection(
    data_dir: Path, splits: Path, tmp_path: Path
) -> None:
    texts = _texts(tmp_path / "t.jsonl", [{"id": "q9", "question": "x"}])
    with pytest.raises(ValueError, match="q9"):
        apply_question_text(select_questions(data_dir, splits, "good"), texts)


@pytest.mark.parametrize(
    ("rows", "match"),
    [
        ([{"id": "q1", "question": "a"}, {"id": "q1", "question": "b"}], "duplicate"),
        ([{"id": "q1", "question": ""}], "q1"),
        ([{"id": "q1"}], "q1"),
    ],
)
def test_question_text_refuses_duplicate_or_empty_rows(
    data_dir: Path, splits: Path, tmp_path: Path, rows: list[dict], match: str
) -> None:
    texts = _texts(tmp_path / "t.jsonl", rows)
    with pytest.raises(ValueError, match=match):
        apply_question_text(select_questions(data_dir, splits, "good"), texts)


def test_the_eval_version_follows_question_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from da_agent.llm.factory import build_routes
    from eval.datamate.run import eval_manifest

    monkeypatch.setattr("da_agent.manifest.REPO_ROOT", tmp_path / "no-git")
    monkeypatch.setenv("DA_AGENT_GIT_SHA", "abc")
    rows = [{"id": "q1", "question": "doanh thu"}]
    first = _texts(tmp_path / "a.jsonl", rows)
    renamed = _texts(tmp_path / "b.jsonl", [{**rows[0], "raw": "ignored"}])
    edited = _texts(tmp_path / "c.jsonl", [{"id": "q1", "question": "doanh số"}])
    routes = build_routes("ollama:m", {})

    version = eval_manifest(_manifest_args(None, first), routes)["version"]

    assert eval_manifest(_manifest_args(None, renamed), routes)["version"] == version
    assert eval_manifest(_manifest_args(None, edited), routes)["version"] != version
    assert eval_manifest(_manifest_args(None), routes)["version"] != version


def test_run_writes_submissions_with_the_given_writer(data_dir: Path, tmp_path: Path) -> None:
    output = tmp_path / "out"
    llm, ledger, _ = make_llm([answer(1)])
    questions = read_jsonl(data_dir / "questions.jsonl")[:1]

    def writer(id_: str, result: AgentResult) -> dict:
        assert result.answer is not None
        return {"id": id_, "kind": result.answer.kind, "value": result.answer.value}

    run_questions(questions, data_dir, llm, ledger, RunConfig(output), submission_fn=writer)

    assert read_jsonl(output / "submission.jsonl") == [{"id": "q1", "kind": "number", "value": 1}]
