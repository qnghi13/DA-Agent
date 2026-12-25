# VietNorm End-to-End Eval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One paired run of the `regression` questions that VietNorm changes, original text against
normalized text, with the agent unchanged, scored and reported against a decision rule fixed in
advance.

**Architecture:** VietNorm (repo `~/projects/pytorch`, its own venv) gains `da_eval normalize`,
which writes normalized question texts. DA-Agent gains `--question-text` in `eval.datamate.run`
(replace texts by id after selection) and a small scorer comparison, `eval.scorer.compare`.
Normalization runs once on the local GPU; each arm runs once on Groq.

**Tech Stack:** Python 3.12 (DA-Agent, uv, pytest, ruff); VietNorm venv (torch, transformers,
peft, bitsandbytes, pytest).

**Spec:** [2026-12-23-vietnorm-eval.md](2026-12-23-vietnorm-eval.md)

## Global Constraints

- No change to `src/`, the graph, prompts, or tools. DA-Agent changes only in `eval/`.
- `train/` is read-only; the normalizer reads only `train/questions.jsonl`, never `answers.jsonl`.
- Any file holding question text goes under `DA-Agent/eval/reports/` (gitignored). Nothing with
  question text in `docs/` or in either repo's commits.
- Normalizer: `google/gemma-4-E2B-it`, NF4, `adapter_da` from the HF cache
  (`qnghi13/vilexnorm-gemma4-e2b-gguf`, revision `3686ade0abd74e1fac5039bd053cd2ee6e825754`),
  glossary `domains/ban_hang.yaml`, `postprocess(max_ratio=2.0)`.
- One run per arm (user, 2026-12-23). Route `groq:openai/gpt-oss-20b`, `--agent graph`,
  `--workers 2`, the same commit and datasets for both arms.
- Decision threshold `T = ceil(1.6 * sqrt(n))`, n = number of changed questions, fixed before the
  run.
- Ask the user before the Groq runs (Task 4), with n, T, and the cost estimate
  (`n * 2 * $0.0021`).
- Commit only when the user asks (both repos). VietNorm code comments are in Vietnamese;
  DA-Agent code and docs in English, learning notes in Vietnamese.

## Review Focus

- A `--question-text` file from another set (ids not in the selected questions): the run refuses
  before any model call. Test in Task 1.
- The two arms written to one output dir: the second would resume the first's answers. The
  manifest version must differ by question text, and the runbook uses separate dirs. Test in
  Task 1.
- A normalized text that `postprocess` rejected (fallback to the original, token-joined): it
  must not count as changed when only whitespace differs. Test in Task 2.
- A `regression` id whose shop is a holdout shop: the normalizer refuses. Test in Task 2.
- A submission missing an id in one arm (a failed question): it compares as abstained, not
  dropped. Test in Task 3.

---

### Task 1: `--question-text` in the DataMate runner

**Files:**
- Modify: `eval/datamate/run.py`
- Test: `tests/unit/test_datamate_eval.py`

**Interfaces:**
- Produces: `apply_question_text(questions: list[dict[str, Any]], path: Path) -> list[dict[str, Any]]`;
  CLI flag `--question-text PATH` (JSONL rows with at least `id` and `question`; other fields
  ignored); manifest `limits["question_text"]`: `fingerprint({id: question, ...})` or `None`.

- [ ] **Step 1: Write the failing tests** (use the file's `data_dir` and `splits` fixtures)

```python
def test_question_text_replaces_only_the_text_of_matching_ids(data_dir, splits, tmp_path):
    texts = tmp_path / "t.jsonl"
    texts.write_text(json.dumps({"id": "q1", "question": "doanh thu", "raw": "x"}) + "\n")
    questions = select_questions(data_dir, splits, "good")
    out = apply_question_text(questions, texts)
    assert [q["id"] for q in out] == ["q1", "q2"]
    assert out[0]["question"] == "doanh thu"
    assert {k: v for k, v in out[0].items() if k != "question"} == {
        k: v for k, v in questions[0].items() if k != "question"}
    assert out[1] == questions[1]
    assert questions[0]["question"] != "doanh thu"  # input not mutated

def test_question_text_refuses_ids_outside_the_selection(data_dir, splits, tmp_path):
    texts = tmp_path / "t.jsonl"
    texts.write_text(json.dumps({"id": "q9", "question": "x"}) + "\n")
    with pytest.raises(ValueError, match="q9"):
        apply_question_text(select_questions(data_dir, splits, "good"), texts)

def test_question_text_refuses_duplicate_or_empty_rows(data_dir, splits, tmp_path):
    # duplicate id -> ValueError matching "duplicate"; question "" or missing -> ValueError matching "q1"

def test_the_eval_version_follows_question_text(tmp_path, monkeypatch):
    # like test_the_eval_version_follows_metric_definitions_not_their_file_name:
    # _manifest_args gains question_text=None; same content under another file name -> same
    # version; edited text -> different version; None -> different version.
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest tests/unit/test_datamate_eval.py -k "question_text" -v`
Expected: FAIL, `apply_question_text` cannot be imported.

- [ ] **Step 3: Implement** `apply_question_text` (read with `load_jsonl`; errors name the id),
  the `--question-text` flag (help: "JSONL of {id, question}: replaces question texts of the
  selected set, for text ablations"), the call in `main` right after `select_questions` /
  `all_questions`, and `limits["question_text"]` in `eval_manifest` via
  `getattr(args, "question_text", None)` (fingerprint of the id→text mapping, so a renamed file
  keeps the version). Update the module docstring's option list if it has one.

- [ ] **Step 4: Run the file's tests and lint**

Run: `uv run pytest tests/unit/test_datamate_eval.py -q && uv run ruff check eval tests && uv run ruff format --check eval tests`
Expected: all pass.

- [ ] **Step 5: Commit** (only when the user asks): `feat(eval): --question-text replaces question texts by id`

### Task 2: `da_eval normalize` in VietNorm

**Files** (repo `/home/qnghi13/projects/pytorch`):
- Modify: `src/vlnorm/da_eval.py`
- Test: `tests/test_da_eval.py`

**Interfaces:**
- Produces: CLI `python -m vlnorm.da_eval normalize --model M [--adapter DIR] [--load_in_4bit]
  --glossary YAML --questions JSONL --splits JSON --set NAME --out JSONL [--batch_size N]
  [--max_ratio 2.0]`.
- Output `--out`: one row per selected question, in `questions.jsonl` order:
  `{"id", "question", "original", "raw", "changed": bool, "changes": [[old, new, kind], ...]}`,
  `question` = postprocessed text, `kind` in `"diacritics" | "expansion" | "other"`.
  Also `<out stem>_changed.jsonl` (only rows with `changed`), and `<out stem>.config.json`:
  model, adapter path and sha256 of `adapter_model.safetensors`, sha256 of questions file and
  glossary, set name, `n`, `n_changed`, counts per kind, `n_with_glossary`, seconds,
  `peak_vram_gb`, `n_regenerated`.

- [ ] **Step 1: Write the failing tests** (fake `load_for_inference` and `chat_generate` as in
  `test_run_writes_preds_outside_results`)

```python
def test_normalize_writes_changed_rows_and_kinds(tmp_path, monkeypatch):
    # questions: a "dt thang nay" (biz_1), b "Doanh thu" (biz_1), c "x" (biz_9, not in set)
    # splits: {"holdout_shops": ["biz_9"], "question_sets": {"s": ["a", "b"]}}
    # fake outputs: "doanh thu tháng này", "Doanh  thu"
    rows = read_jsonl(out)
    assert [r["id"] for r in rows] == ["a", "b"]
    assert rows[0]["changed"] and not rows[1]["changed"]   # whitespace-only is not a change
    assert ["dt", "doanh thu", "expansion"] in rows[0]["changes"]
    assert ["thang", "tháng", "diacritics"] in rows[0]["changes"]
    assert [r["id"] for r in read_jsonl(changed_path)] == ["a"]
    cfg = json.loads(config_path.read_text())
    assert cfg["n"] == 2 and cfg["n_changed"] == 1 and "dt thang" not in config_path.read_text()

def test_normalize_refuses_a_set_touching_holdout_shops(tmp_path, monkeypatch):
    # set ["a", "c"], c in biz_9 -> SystemExit or ValueError matching "holdout", before loading the model

def test_normalize_refuses_unknown_set(tmp_path, monkeypatch):
    # --set nope -> error naming "nope"
```

- [ ] **Step 2: Run them and see them fail**

Run: `cd ~/projects/pytorch && .venv/bin/python -m pytest tests/test_da_eval.py -k normalize -v`
Expected: FAIL, no `normalize` subcommand.

- [ ] **Step 3: Implement `cmd_normalize(args) -> None`**, reusing `build_da_messages`,
  `load_glossary`, `match_glossary`, `infer_llm.load_for_inference`, `infer_llm.chat_generate`
  (with `generate_batch`, `output_format="sentence"`), `prompts.postprocess`, `sha256_file`.
  Selection and the holdout check happen before the model loads. `changed` compares
  `tokenize(question)` with `tokenize(original)` (NFC, whitespace). `changes`: `difflib.SequenceMatcher`
  over the two token lists, one entry per non-equal opcode with the spans joined by spaces;
  kind `diacritics` if both spans are equal after stripping marks (`unicodedata` NFD, drop
  `Mn`, `đ→d`) and lowercasing, `expansion` if the new span has more tokens or the old span is
  a glossary key, else `other`.

- [ ] **Step 4: Run the whole fast suite**

Run: `cd ~/projects/pytorch && .venv/bin/python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit** (only when the user asks): `feat(da_eval): normalize subcommand for DA-Agent questions`

### Task 3: Per-question comparison of two submissions

**Files:**
- Create: `eval/scorer/compare.py`
- Test: `tests/unit/test_scorer.py`

**Interfaces:**
- Produces: `compare_runs(truths: list[dict], a: list[dict], b: list[dict], ids: list[str]) -> dict`
  with `{"n", "a": summary, "b": summary, "diff": b_score - a_score, "flips": [{"id", "a", "b"}]}`
  (`summary` = `Report.summary()` of `score_submission` on truths filtered to `ids`; `a`/`b` in a
  flip are `"correct" | "wrong" | "abstained"`; flips only where they differ, sorted by id).
  CLI `python -m eval.scorer.compare --answers A --a SUB --b SUB --ids FILE` (FILE: one id per
  line), printing the dict as JSON.

- [ ] **Step 1: Write the failing test**

```python
def test_compare_runs_counts_missing_as_abstained_and_lists_flips():
    truths = [_truth("q1", "number", 1), _truth("q2", "number", 2), _truth("q3", "number", 3)]
    a = [_sub("q1", "number", 1), _sub("q2", "number", 9)]  # q3 missing in a
    b = [_sub("q1", "number", 1), _sub("q2", "number", 2), _sub("q3", "number", 3)]
    out = compare_runs(truths, a, b, ["q1", "q2", "q3"])
    assert out["n"] == 3 and out["a"]["score"] == 0 and out["b"]["score"] == 3 and out["diff"] == 3
    assert out["flips"] == [
        {"id": "q2", "a": "wrong", "b": "correct"},
        {"id": "q3", "a": "abstained", "b": "correct"},
    ]
```

  (`_truth` and `_sub` are the row helpers at the top of `test_scorer.py`: `{"id", "type",
  "answer"}`; use or extend them.)

- [ ] **Step 2: Run it and see it fail**

Run: `uv run pytest tests/unit/test_scorer.py -k compare -v` — Expected: FAIL, import error.

- [ ] **Step 3: Implement `compare_runs` and `main`** with `load_jsonl`, `score_submission`,
  `score_item`; an id in `ids` with no truth row is a `ValueError`.

- [ ] **Step 4: Run tests and lint**

Run: `uv run pytest tests/unit/test_scorer.py -q && uv run ruff check eval tests`
Expected: pass.

- [ ] **Step 5: Commit** (only when the user asks): `feat(eval): compare two submissions question by question`

### Task 4: Normalize, count, ask, run

No code. Paths: `R=eval/reports/vietnorm`, VietNorm venv `~/projects/pytorch/.venv/bin/python`.

- [ ] **Step 1: Normalize ($0, local GPU)**

```bash
cd ~/projects/pytorch && .venv/bin/python -m vlnorm.da_eval normalize \
  --model google/gemma-4-E2B-it --load_in_4bit --batch_size 4 \
  --adapter ~/.cache/huggingface/hub/models--qnghi13--vilexnorm-gemma4-e2b-gguf/snapshots/3686ade0abd74e1fac5039bd053cd2ee6e825754/adapter_da \
  --glossary domains/ban_hang.yaml \
  --questions ~/projects/DA-Agent/train/questions.jsonl \
  --splits ~/projects/DA-Agent/eval/splits/splits.json --set regression \
  --out ~/projects/DA-Agent/eval/reports/vietnorm/normalized.jsonl
```

  Expected: 150 rows, `n_regenerated` reported. Out of memory at batch 4: retry with
  `--batch_size 1`; still out of memory: stop and tell the user (Kaggle fallback).

- [ ] **Step 2: Read the changes.** From `normalized.config.json`: n, kinds. Read every changed
  row by hand and note any product, customer, or code VietNorm altered (count only; the texts
  stay in `eval/reports/`). Write `$R/changed_ids.txt` (one id per line). Compute
  `T = ceil(1.6 * sqrt(n))` and the estimate `n * 2 * $0.0021`.

- [ ] **Step 3: Ask the user** with n, the kinds, names touched, T, and the cost estimate.
  Stop here until they approve.

- [ ] **Step 4: Prepare ($0).** Rebuild the sandbox image and the dev datasets from the saved
  specs of the last `regression` run, with current code:

```bash
docker build -f sandbox/Dockerfile -t da-agent-sandbox:dev .
uv run python -m eval.datamate.prepare --data-dir train \
  --reuse-specs eval/reports/eval-dev-1130/datasets --output-dir $R/prepare --max-cost 0 --workers 4
```

  Expected: 24 shops ok, no model call (ledger empty).

- [ ] **Step 5: Run both arms, original first, the same session**

```bash
IDS=$(tr '\n' ' ' < $R/changed_ids.txt)
COMMON="--data-dir train --set regression --ids $IDS --agent graph --routes groq:openai/gpt-oss-20b \
  --datasets-dir $R/prepare/datasets --max-total-tokens 8000000 --workers 2 --record"
uv run --env-file .env python -m eval.datamate.run $COMMON --output-dir $R/original
uv run --env-file .env python -m eval.datamate.run $COMMON --output-dir $R/normalized \
  --question-text eval/reports/vietnorm/normalized_changed.jsonl
```

  Expected: both print a manifest version, and the two differ; `metrics.json` of each has
  `attempted == n`, its cost, and no `stopped`.

- [ ] **Step 6: Compare**

```bash
uv run python -m eval.scorer.compare --answers train/answers.jsonl \
  --a $R/original/submission.jsonl --b $R/normalized/submission.jsonl --ids $R/changed_ids.txt \
  > $R/compare.json
```

### Task 5: Report

**Files:**
- Modify: `docs/eval/README.md` (new section "Question normalization with VietNorm, `regression`
  (2026-12-23)"), `docs/progress.md`
- Create: `docs/learning/36-vietnorm-normalization.md` (Vietnamese)

- [ ] **Step 1:** In `docs/eval/README.md`: settings (models, adapter revision, glossary sha256,
  datasets, commit, manifest versions), n of 150 changed and the kinds, the table
  (arm | correct | wrong | abstained | score | calls | cost) on the changed subset, `diff` against
  `T`, and the verdict by the decision rule. Then the flips by cause (read each trace in
  `results.jsonl`: an expansion that fixed the metric, a name VietNorm altered, unrelated noise),
  aggregates only, made-up examples only. Normalization time and peak VRAM.
- [ ] **Step 2:** Learning note 36 in Vietnamese: the question, why only changed questions run,
  the noise band, what was found, what it does not show (one run, one model).
- [ ] **Step 3:** `docs/progress.md`: a "Next step" entry with the verdict, the cost, and the
  spend total updated; keep the file under 60 lines.
- [ ] **Step 4:** Tell the user the verdict and the cost. Commit only when asked.
