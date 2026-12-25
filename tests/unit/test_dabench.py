"""InfiAgent-DABench adapter, split, reformat, and scorer, on small synthetic files."""

import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

from da_agent.agent.answer import AgentAnswer, AgentResult
from da_agent.llm.client import CostLedger, LLMClient, Route
from da_agent.llm.types import LLMRequest, LLMResponse, Usage
from eval.dabench import reformat as dabench_reformat
from eval.dabench import run as dabench_run
from eval.dabench import score as dabench_score
from eval.dabench.adapter import (
    dabench_submission,
    dataset_name,
    dataset_names,
    hidden_columns,
    make_uploads,
    runner_rows,
)
from eval.dabench.download import DABENCH_DIR, QUESTIONS_FILE, extract_data
from eval.dabench.splits import load_questions, load_split, make_split, split_ids

DATA = "InfiAgent-x/examples/DA-Agent/data"


def _archive(path: Path, files: dict[str, bytes]) -> Path:
    with tarfile.open(path, "w:gz") as tar:
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return path


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


QUESTIONS, LABELS = b'{"id": 0}\n', b'{"id": 0, "common_answers": []}\n'
EXPECTED = {"da-dev-questions.jsonl": _sha(QUESTIONS), "da-dev-labels.jsonl": _sha(LABELS)}


def _good_archive(tmp_path: Path, extra: dict[str, bytes] | None = None) -> Path:
    files = {
        f"{DATA}/da-dev-questions.jsonl": QUESTIONS,
        f"{DATA}/da-dev-labels.jsonl": LABELS,
        f"{DATA}/da-dev-tables/a.csv": b"x,y\n1,2\n",
        "InfiAgent-x/README.md": b"readme",
        **(extra or {}),
    }
    return _archive(tmp_path / "src.tar.gz", files)


def test_extract_keeps_only_the_data_folder(tmp_path: Path) -> None:
    target = tmp_path / "dabench"

    extract_data(_good_archive(tmp_path), target, EXPECTED)

    assert (target / "da-dev-questions.jsonl").read_bytes() == QUESTIONS
    assert (target / "da-dev-tables" / "a.csv").read_bytes() == b"x,y\n1,2\n"
    assert not list(target.rglob("README.md"))


def test_extract_refuses_a_wrong_hash(tmp_path: Path) -> None:
    target = tmp_path / "dabench"
    with pytest.raises(ValueError, match=r"da-dev-labels\.jsonl"):
        extract_data(_good_archive(tmp_path), target, {**EXPECTED, "da-dev-labels.jsonl": "0" * 64})
    assert not target.exists()


def test_extract_refuses_to_overwrite_different_files(tmp_path: Path) -> None:
    target = tmp_path / "dabench"
    extract_data(_good_archive(tmp_path), target, EXPECTED)
    extract_data(_good_archive(tmp_path), target, EXPECTED)  # same contents: fine

    (target / "da-dev-tables" / "a.csv").write_bytes(b"changed")
    with pytest.raises(ValueError, match=r"a\.csv"):
        extract_data(_good_archive(tmp_path), target, EXPECTED)


def test_extract_refuses_paths_outside_the_target(tmp_path: Path) -> None:
    archive = _good_archive(tmp_path, {f"{DATA}/../../../evil": b"x"})
    with pytest.raises(ValueError):
        extract_data(archive, tmp_path / "dabench", EXPECTED)
    assert not (tmp_path / "evil").exists()


# --------------------------------------------------------------------------- split


def _questions(counts: dict[str, int]) -> list[dict]:
    rows, next_id = [], 0
    for file_name, count in counts.items():
        for _ in range(count):
            rows.append({"id": next_id, "file_name": file_name})
            next_id += 1
    return rows


FILES = {"a.csv": 1, "b.csv": 2, "c.csv": 3, "d.csv": 4, "e.csv": 5, "f.csv": 2}


def test_split_keeps_each_file_on_one_side() -> None:
    questions = _questions(FILES)

    split = make_split(questions, seed=1, test_min=8)

    assert not set(split["dev_files"]) & set(split["test_files"])
    assert sorted(split["dev_files"] + split["test_files"]) == sorted(FILES)
    assert sorted(split["dev_ids"] + split["test_ids"]) == [q["id"] for q in questions]
    assert len(split["test_ids"]) >= 8
    by_file = {q["id"]: q["file_name"] for q in questions}
    assert {by_file[i] for i in split["test_ids"]} == set(split["test_files"])
    assert split_ids(split, "all") == set(range(len(questions)))
    assert split_ids(split, "dev") == set(split["dev_ids"])


def test_split_is_reproducible() -> None:
    questions = _questions(FILES)

    first = make_split(questions, seed=1, test_min=8)

    assert make_split(questions, seed=1, test_min=8) == first
    assert any(
        make_split(questions, seed=s, test_min=8)["test_files"] != first["test_files"]
        for s in range(2, 6)
    )


@pytest.mark.skipif(
    not (DABENCH_DIR / QUESTIONS_FILE).exists(), reason="InfiAgent-DABench data not downloaded"
)
def test_committed_split_matches_the_pinned_data() -> None:
    split = load_split()

    assert make_split(load_questions(DABENCH_DIR)) == split
    assert len(split["test_ids"]) >= 128
    assert len(split_ids(split, "all")) == 257


# --------------------------------------------------------------------------- adapter


def test_dataset_names_are_safe_and_unique() -> None:
    assert dataset_name("2014_q4.csv") == "2014_q4"
    assert dataset_name("Happiness Rank 2015.csv") == "happiness_rank_2015"
    assert dataset_names(["a.csv", "B-c.csv"]) == {"a.csv": "a", "B-c.csv": "b_c"}
    with pytest.raises(ValueError, match="a_b"):
        dataset_names(["a-b.csv", "a_b.csv"])


def test_runner_rows_carry_question_constraints_and_format() -> None:
    questions = [
        {"id": 3, "question": "Q3?", "constraints": "C3", "format": "@x[v]", "file_name": "T.csv"},
        {"id": 5, "question": "Q5?", "constraints": "C5", "format": "@y[v]", "file_name": "u.csv"},
    ]

    rows = runner_rows(questions, {5, 3})

    assert rows == [
        {"id": "dab_3", "business_id": "t", "as_of_date": "2024-01-10",
         "question": "Q3?\n\nC3\n\nAnswer format: @x[v]"},
        {"id": "dab_5", "business_id": "u", "as_of_date": "2024-01-10",
         "question": "Q5?\n\nC5\n\nAnswer format: @y[v]"},
    ]  # fmt: skip
    assert runner_rows(questions, {5}) == rows[1:]


def test_make_uploads_copies_each_file_into_its_own_upload(tmp_path: Path) -> None:
    tables = tmp_path / "da-dev-tables"
    tables.mkdir()
    (tables / "My File.csv").write_text("a,b\n1,2\n")

    uploads = make_uploads(tmp_path, ["My File.csv"])
    make_uploads(tmp_path, ["My File.csv"])

    assert uploads == tmp_path / "uploads"
    assert [p.relative_to(uploads).as_posix() for p in uploads.rglob("*") if p.is_file()] == [
        "my_file/My File.csv"
    ]


def test_dabench_submission_keeps_kind_value_and_reason() -> None:
    answered = AgentResult(answer=AgentAnswer("number", 1.5, "mean of fare"))
    refused = AgentResult(answer=AgentAnswer("unanswerable", reason="needs a t-test"))

    assert dabench_submission("dab_1", answered) == {
        "id": "dab_1", "kind": "number", "value": 1.5, "reason": "mean of fare"
    }  # fmt: skip
    assert dabench_submission("dab_2", refused)["kind"] == "unanswerable"
    assert dabench_submission("dab_3", AgentResult(answer=None, stop_reason="budget")) == {
        "id": "dab_3", "kind": None, "value": None, "reason": None
    }  # fmt: skip


def test_hidden_columns_are_the_sensitive_sources(tmp_path: Path) -> None:
    (tmp_path / "t").mkdir()
    spec = {"tables": [{"columns": [
        {"source": "Name", "name": "name", "sensitive": True},
        {"source": "Fare", "name": "fare", "sensitive": False},
    ]}]}  # fmt: skip
    (tmp_path / "t" / "spec.json").write_text(json.dumps(spec))

    assert hidden_columns(tmp_path, "t") == {"Name"}


# --------------------------------------------------------------------------- run


def _dabench_dir(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "dabench"
    root.mkdir()
    rows = [
        {"id": 1, "question": "Q1", "constraints": "C", "format": "@a[v]", "file_name": "x.csv"},
        {"id": 2, "question": "Q2", "constraints": "C", "format": "@b[v]", "file_name": "y.csv"},
    ]
    (root / QUESTIONS_FILE).write_text("".join(json.dumps(r) + "\n" for r in rows))
    split = tmp_path / "splits.json"
    split.write_text(json.dumps({"dev_ids": [1], "test_ids": [2]}))
    return root, split


def _run_args(tmp_path: Path, root: Path, split: Path, *extra: str) -> list[str]:
    return [
        "--dabench-dir", str(root), "--splits", str(split), "--datasets-dir", str(tmp_path / "ds"),
        "--routes", "ollama:m", "--output-dir", str(tmp_path / "out"),
        "--max-total-tokens", "1000", *extra,
    ]  # fmt: skip


@pytest.mark.parametrize("name", ["test", "all"])
def test_run_refuses_test_questions_without_the_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, name: str
) -> None:
    root, split = _dabench_dir(tmp_path)
    called = []
    monkeypatch.setattr(dabench_run, "run_questions", lambda *a, **k: called.append(1))

    code = dabench_run.main(["--set", name, *_run_args(tmp_path, root, split)])

    assert code != 0 and "include-test" in capsys.readouterr().err and not called


def test_run_passes_dabench_rows_and_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, split = _dabench_dir(tmp_path)
    seen: dict = {}

    def fake_run(questions, data_dir, llm, ledger, config, **kwargs):
        seen.update(questions=questions, config=config, **kwargs)
        config.output_dir.mkdir(parents=True, exist_ok=True)
        return {"attempted": len(questions)}

    monkeypatch.setattr("da_agent.manifest.REPO_ROOT", tmp_path / "no-git")
    monkeypatch.setenv("DA_AGENT_GIT_SHA", "abc")
    monkeypatch.setattr(dabench_run, "run_questions", fake_run)
    monkeypatch.setattr(dabench_run, "Runner", lambda config: object())

    code = dabench_run.main(
        ["--set", "dev", "--agent", "graph", "--analysis", *_run_args(tmp_path, root, split)]
    )

    assert code == 0
    assert [q["id"] for q in seen["questions"]] == ["dab_1"]
    assert seen["submission_fn"] is dabench_run.dabench_submission
    assert seen["config"].analysis is True
    assert seen["config"].manifest["limits"]["analysis"] is True
    metrics = json.loads((tmp_path / "out" / "metrics.json").read_text())
    assert metrics["benchmark"] == "infiagent-dabench" and metrics["set"] == "dev"


# --------------------------------------------------------------------------- reformat


class _Scripted:
    provider = "fake"

    def __init__(self, replies: list[str]) -> None:
        self.replies, self.requests = list(replies), []

    def complete(self, request: LLMRequest, model: str) -> LLMResponse:
        self.requests.append(request)
        return LLMResponse(
            content=self.replies.pop(0), usage=Usage(input_tokens=5, output_tokens=5)
        )


def _llm(replies: list[str]) -> tuple[LLMClient, _Scripted]:
    adapter = _Scripted(replies)
    return LLMClient(
        [Route(adapter, "m")], CostLedger(), sleep=lambda _: None, max_retries=0
    ), adapter


def test_answer_names_follow_the_format() -> None:
    names = dabench_reformat.answer_names("@mean_fare[v] where ... @median[w], @mean_fare[v]")
    assert names == ["mean_fare", "median"]


@pytest.mark.parametrize("kind", [None, "unanswerable"])
def test_reformat_skips_answers_without_a_value(kind: str | None) -> None:
    llm, adapter = _llm([])
    answer = {"kind": kind, "value": None, "reason": "needs scipy"}

    assert dabench_reformat.reformat_one(llm, "@a[v]", answer, run_id="dab_1") == ""
    assert adapter.requests == []


def test_reformat_sends_only_the_format_and_the_answer() -> None:
    llm, adapter = _llm(["@mean_fare[27.83]"])
    answer = {"kind": "number", "value": 27.8346, "reason": "mean of Fare", "sql": "CANARY-SQL"}

    out = dabench_reformat.reformat_one(
        llm, "@mean_fare[mean_fare_value] 2 decimals", answer, "dab_1"
    )

    assert out == "@mean_fare[27.83]"
    request = adapter.requests[0]
    sent = "\n".join(m.content or "" for m in request.messages)
    user = request.messages[-1].content or ""
    assert "@mean_fare[mean_fare_value] 2 decimals" in user
    assert "27.8346" in user and "mean of Fare" in user
    assert "CANARY-SQL" not in sent
    assert request.temperature == 0 and request.tools == []


def test_reformat_cli_writes_one_row_per_submission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _ = _dabench_dir(tmp_path)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    submissions = [
        {"id": "dab_1", "kind": "number", "value": 1, "reason": "r"},
        {"id": "dab_2", "kind": None, "value": None, "reason": None},
    ]
    (run_dir / "submission.jsonl").write_text("".join(json.dumps(r) + "\n" for r in submissions))
    adapter = _Scripted(["@a[1]"])

    def client(routes: list, ledger: CostLedger) -> LLMClient:
        return LLMClient([Route(adapter, "m")], ledger, sleep=lambda _: None, max_retries=0)

    monkeypatch.setattr(dabench_reformat, "_client", client)

    code = dabench_reformat.main(
        ["--run-dir", str(run_dir), "--routes", "ollama:m", "--dabench-dir", str(root)]
    )

    assert code == 0
    rows = [json.loads(line) for line in (run_dir / "reformatted.jsonl").read_text().splitlines()]
    assert [(r["id"], r["response"]) for r in rows] == [("dab_1", "@a[1]"), ("dab_2", "")]
    assert rows[0]["raw_answer"] == submissions[0]
    meta = json.loads((run_dir / "reformat.json").read_text())
    assert meta["version"] == dabench_reformat.REFORMAT_VERSION and meta["calls"] == 1


# --------------------------------------------------------------------------- score


def test_matching_follows_the_benchmark() -> None:
    assert not dabench_score.is_equal("No", "no")
    assert dabench_score.is_equal("0.50", "0.5")
    assert dabench_score.is_equal("1e-3", "0.001")
    assert dabench_score.is_equal("linear", "linear")
    assert not dabench_score.is_equal(None, "1")


def test_extract_takes_the_last_occurrence_and_ignores_prose() -> None:
    assert dabench_score.extract_answers("So: @a[1]\n@b[x] then @a[2]") == {"a": "2", "b": "x"}


NUMBER = {"kind": "number", "value": 1, "reason": None}


def _q(id_: int, concepts: list[str], level: str = "easy") -> dict:
    return {"id": id_, "concepts": concepts, "level": level, "file_name": "f.csv"}


def test_missing_responses_count_as_wrong_but_not_in_answered_accuracy() -> None:
    questions = [_q(1, ["Summary Statistics"]), _q(2, ["Summary Statistics"])]
    labels = [{"id": 1, "common_answers": [["m", "1"]]}, {"id": 2, "common_answers": [["m", "2"]]}]
    reformatted = [
        {"id": "dab_1", "response": "@m[1]", "raw_answer": NUMBER},
        {"id": "dab_2", "response": "", "raw_answer": {"kind": None}},
    ]

    result = dabench_score.score(
        questions, labels, reformatted, {"dev_ids": [1, 2], "test_ids": []}
    )

    every = result["all"]
    assert every["n"] == 2 and every["accuracy_by_question"] == 0.5
    assert every["answered_accuracy"] == 1.0
    assert every["miss_kinds"] == {"no_answer": 1}
    assert every["by_concept"]["Summary Statistics"] == {"n": 2, "correct": 1, "accuracy": 0.5}
    low, high = every["accuracy_interval"]
    assert 0 < low < 0.5 < high < 1


def test_a_question_without_a_reformatted_row_counts_as_no_answer() -> None:
    result = dabench_score.score(
        [_q(1, ["A"])],
        [{"id": 1, "common_answers": [["m", "1"]]}],
        [],
        {"dev_ids": [1], "test_ids": []},
    )
    assert result["all"]["accuracy_by_question"] == 0 and result["all"]["miss_kinds"] == {
        "no_answer": 1
    }


def test_miss_kinds() -> None:
    labels = [["m", "27.83"]]
    kind = dabench_score.miss_kind
    assert kind(labels, "@m[27.83]", {"kind": "number", "value": 27.8346}) is None
    assert kind(labels, "@other[35.0]", {"kind": "number", "value": 35.0}) == "format"
    assert kind(labels, "@other[27.83]", {"kind": "number", "value": 27.8346}) == "reformat"
    assert kind(labels, "@m[27.8]", {"kind": "number", "value": 27.8346}) == "reformat"
    assert kind(labels, "@m[35.1]", {"kind": "number", "value": 35.1}) == "value"
    assert kind(labels, "", {"kind": None, "value": None}) == "no_answer"
    assert kind(labels, "", {"kind": "unanswerable", "value": None}) == "no_answer"
    assert (
        kind([["a", "1"], ["b", "2"]], "@a[1]@b[3]", {"kind": "list", "value": [1, 2]}) == "value"
    )


def test_metrics_match_the_official_definitions() -> None:
    questions = [_q(1, ["A"]), _q(2, ["A"])]
    labels = [
        {"id": 1, "common_answers": [["a", "1"]]},
        {"id": 2, "common_answers": [["b", "2"], ["c", "3"]]},
    ]
    reformatted = [
        {"id": "dab_1", "response": "@a[0]", "raw_answer": NUMBER},
        {"id": "dab_2", "response": "@b[2]@c[0]", "raw_answer": NUMBER},
    ]

    every = dabench_score.score(
        questions, labels, reformatted, {"dev_ids": [1, 2], "test_ids": []}
    )["all"]

    assert every["accuracy_by_question"] == 0
    assert every["proportional_by_sub_question"] == 0.25  # (0/1 + 1/2) / 2
    assert every["accuracy_by_sub_question"] == round(1 / 3, 4)


def test_test_ids_never_appear_in_details_or_score_file(tmp_path: Path) -> None:
    root = tmp_path / "dabench"
    root.mkdir()
    questions = [_q(1, ["A"]), _q(7, ["A"])]
    labels = [{"id": 1, "common_answers": [["m", "1"]]}, {"id": 7, "common_answers": [["m", "7"]]}]
    (root / QUESTIONS_FILE).write_text("".join(json.dumps(r) + "\n" for r in questions))
    (root / "da-dev-labels.jsonl").write_text("".join(json.dumps(r) + "\n" for r in labels))
    split = tmp_path / "splits.json"
    split.write_text(json.dumps({"dev_ids": [1], "test_ids": [7]}))
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    rows = [
        {"id": "dab_1", "response": "@m[1]", "raw_answer": NUMBER},
        {"id": "dab_7", "response": "@m[7]", "raw_answer": NUMBER},
    ]
    (run_dir / "reformatted.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))

    code = dabench_score.main(
        ["--run-dir", str(run_dir), "--dabench-dir", str(root), "--splits", str(split)]
    )

    assert code == 0
    score_text = (run_dir / "score.json").read_text()
    details = [
        json.loads(line) for line in (run_dir / "dev_details.jsonl").read_text().splitlines()
    ]
    assert [d["id"] for d in details] == ["dab_1"]
    assert "dab_7" not in score_text
    assert json.loads(score_text)["test"]["accuracy_by_question"] == 1.0


def test_an_empty_reformat_of_a_right_raw_value_is_a_reformat_miss() -> None:
    # The agent's raw value equals the label, but the reformat call returned nothing.
    assert dabench_score.miss_kind([["n", "25"]], "", {"kind": "number", "value": 25}) == "reformat"


def test_reformat_v2_allows_room_for_reasoning() -> None:
    """v1 capped output at 256 tokens: a reasoning model spent them all and answered nothing."""
    llm, adapter = _llm(["@a[1]"])

    dabench_reformat.reformat_one(llm, "@a[v]", {"kind": "number", "value": 1, "reason": ""}, "x")

    assert adapter.requests[0].max_output_tokens == 2048
    assert dabench_reformat.REFORMAT_VERSION == 2
