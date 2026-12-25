# InfiAgent-DABench Eval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the unchanged agent (graph, `--analysis` on) once on the 257 InfiAgent-DABench
validation questions, reformat its answers into `@name[value]`, score them by the benchmark's
rules, and report all / dev / test results next to the paper's leaderboard.

**Architecture:** A new package `eval/dabench/` (download, split, adapter, run, reformat, score)
reuses the DataMate runner (`eval.datamate.run.run_questions`, `eval_routes`, `eval_client`,
`eval_manifest`) and the generic upload preparation (`eval.ingestion.prepare`). The only change
outside the package is an optional submission writer in `run_questions`.

**Tech Stack:** Python 3.12, uv, pytest, ruff, pyright; Docker sandbox; Groq `gpt-oss-20b`.

**Spec:** [2026-12-23-dabench-eval.md](2026-12-23-dabench-eval.md)

## Global Constraints

- No change to `src/` or `web/`. All benchmark code under `eval/dabench/`.
- Source: `https://codeload.github.com/InfiAgent/InfiAgent/tar.gz/3d6c4a70198e0a41fadf539f5b43c88b8c1a2d9c`,
  folder `InfiAgent-<sha>/examples/DA-Agent/data/`. sha256 `da-dev-questions.jsonl`
  `49ae783b20ecb60449ce1443c524e89f8ca8353a04e05e4d14a055b7a6f06126`, `da-dev-labels.jsonl`
  `83b8fb8133c1794fcb6b42435e9cce124d22f68b71e2eedb37c973e40b5a18c2`, 257 rows each.
- `DABENCH_DIR` default `benchmarks/infiagent-dabench/` (repo root), gitignored. No benchmark
  data in commits, images, or `docs/`; `splits.json` holds only ids and file names.
- Only `eval/dabench/score.py` reads `da-dev-labels.jsonl`.
- Split seed `20261223`; test gets files until it holds ≥ 128 questions.
- Question ids `dab_<id>`; `as_of_date` `2024-01-10`; question text
  `f"{question}\n\n{constraints}\n\nAnswer format: {format}"`.
- Run: `--agent graph --analysis`, Groq `openai/gpt-oss-20b`, default per-question limits,
  one run. Test-split questions only with `--include-test`.
- `REFORMAT_VERSION = 1`, frozen before the first score.
- Test ids: aggregates only, anywhere outside `score.py`'s memory.
- Ask the user before every step that calls a real model (Task 8), with an estimate.
- Commit only when the user asks.

## Review Focus

- A question with no response (abstain, skipped shop, failed run) must count as not correct in
  our headline, while the official script drops it from its denominator: parity compares only
  questions with a non-empty response. Test in Task 7.
- Exact matching as the benchmark does it: `"No"` against `"no"` is wrong, `"0.50"` against
  `"0.5"` is right (float), `"1e-3"` against `"0.001"` is right. No extra normalization. Test in
  Task 7.
- A reformat response with prose around the lines, or a name twice: parsing follows the official
  regex and `dict(zip(...))`, so the last occurrence wins. Test in Task 7.
- `--set test` or `--set all` without `--include-test`: refused before any model call. Test in
  Task 5.
- Two CSV files whose stems map to the same dataset name: refused. Test in Task 4.

---

### Task 1: Optional submission writer in `run_questions`

**Files:**
- Modify: `eval/datamate/run.py`
- Test: `tests/unit/test_datamate_eval.py`

**Interfaces:**
- Produces: `run_questions(..., submission_fn: Callable[[str, AgentResult], dict[str, Any]] = to_submission)`;
  every `submission.jsonl` line is `submission_fn(question_id, result)`.

- [ ] **Step 1: Write the failing test** `test_run_writes_submissions_with_the_given_writer`:
  run one question (the file's existing fake-LLM pattern, e.g. as in
  `test_run_writes_submission_results_and_metrics`) with
  `submission_fn=lambda id_, r: {"id": id_, "reason": r.answer.reason}`; assert the
  `submission.jsonl` row equals that dict. Run it: fails with an unexpected keyword.
- [ ] **Step 2: Implement**: thread the parameter through to the worker that calls
  `to_submission` today; the default keeps DataMate output byte-identical.
- [ ] **Step 3: Verify**: `uv run pytest tests/unit/test_datamate_eval.py -q` passes.

### Task 2: Download

**Files:**
- Create: `eval/dabench/__init__.py`, `eval/dabench/download.py`
- Modify: `.gitignore` (add `/benchmarks/`)
- Test: `tests/unit/test_dabench.py`

**Interfaces:**
- Produces: `DABENCH_DIR: Path`; `SOURCE_SHA`, `SOURCE_URL`, `EXPECTED_SHA256: dict[str, str]`;
  `extract_data(archive: Path, target: Path, expected: dict[str, str] = EXPECTED_SHA256) -> None`;
  `download(target: Path = DABENCH_DIR) -> None` (fetch to a temp file, then `extract_data`);
  CLI `python -m eval.dabench.download [--dir D]`.

- [ ] **Step 1: Write the failing tests** (build a small `.tar.gz` in `tmp_path` with the layout
  `InfiAgent-x/examples/DA-Agent/data/{da-dev-questions.jsonl, da-dev-labels.jsonl,
  da-dev-tables/a.csv}` plus an unrelated `InfiAgent-x/README.md`, and pass `expected` with its
  hashes):
  - `test_extract_keeps_only_the_data_folder`: `target` holds the two JSONL files and
    `da-dev-tables/a.csv`, and no `README.md`.
  - `test_extract_refuses_a_wrong_hash`: an `expected` hash that differs → `ValueError` naming
    the file; `target` not created.
  - `test_extract_refuses_to_overwrite_different_files`: a `target` with a different
    `da-dev-labels.jsonl` → `ValueError`; same contents → no error.
  - `test_extract_refuses_paths_outside_the_target`: a member named `../evil` → `ValueError`.
- [ ] **Step 2: Run them**: `uv run pytest tests/unit/test_dabench.py -q` fails on import.
- [ ] **Step 3: Implement** with `tarfile` (`filter="data"`), extracting into a temp dir, checking
  hashes, then moving into `target`. `urllib.request` with a generic User-Agent; no other
  network code.
- [ ] **Step 4: Verify**: tests pass; `uv run ruff check . && uv run pyright eval/dabench`.

### Task 3: Split

**Files:**
- Create: `eval/dabench/splits.py`, `eval/dabench/splits.json` (generated in Step 5)
- Test: `tests/unit/test_dabench.py`

**Interfaces:**
- Produces: `load_questions(dabench_dir: Path) -> list[dict]`;
  `make_split(questions: list[dict], seed: int = 20261223, test_min: int = 128) -> dict` returning
  `{"seed", "source_sha", "test_min", "dev_files", "test_files", "dev_ids", "test_ids"}` (sorted
  lists; ids are the benchmark's integer ids); `SPLITS_PATH`; `load_split(path: Path = SPLITS_PATH) -> dict`;
  `split_ids(split: dict, name: str) -> set[int]` for `"dev" | "test" | "all"`;
  CLI `python -m eval.dabench.splits [--write]` (prints counts; writes only with `--write` and only
  when the file does not exist).

- [ ] **Step 1: Write the failing tests**:
  - `test_split_keeps_each_file_on_one_side`: 6 synthetic files with 1–5 questions each; no file
    in both lists, every question id in exactly one split, test ≥ `test_min`.
  - `test_split_is_reproducible`: same input and seed → same result; another seed → a different
    `test_files` (for this fixture).
  - `test_committed_split_matches_the_pinned_data` (skip unless `DABENCH_DIR` has the data):
    `make_split(load_questions(DABENCH_DIR))` equals `load_split()`, test ≥ 128, 257 ids in all.
- [ ] **Step 2: Run them**: fail on import.
- [ ] **Step 3: Implement**: `random.Random(seed).shuffle(sorted(files))`, files to test in that
  order until `len(test_ids) >= test_min`.
- [ ] **Step 4: Verify**: the two synthetic tests pass.
- [ ] **Step 5: Generate** (after Task 8 Step 1 has downloaded the data):
  `uv run python -m eval.dabench.splits --write`; then the third test passes. Record the counts
  (files and questions per side) in the ledger.

### Task 4: Adapter

**Files:**
- Create: `eval/dabench/adapter.py`
- Test: `tests/unit/test_dabench.py`

**Interfaces:**
- Produces:
  - `dataset_name(file_name: str) -> str` (stem, lowercase, runs of non-alphanumerics → `_`).
  - `dataset_names(file_names: Iterable[str]) -> dict[str, str]` (file → name; `ValueError` on a
    collision).
  - `runner_rows(questions: list[dict], ids: set[int]) -> list[dict]` with `id` `dab_<id>`,
    `business_id`, `question`, `as_of_date` as in Global Constraints, in benchmark order.
  - `make_uploads(dabench_dir: Path, file_names: Iterable[str]) -> Path` → copies each CSV to
    `<dabench_dir>/uploads/<name>/<file_name>`, returns the uploads dir; idempotent.
  - `prepared_opener(datasets_root: Path, runner: QueryRunner) -> Callable[[str], ShopContext]`
    (`SandboxDataset.open`, no documents; `UnsupportedShopError` when the build report is missing).
  - `dabench_submission(question_id: str, result: AgentResult) -> dict` →
    `{"id", "kind", "value", "reason"}` (`kind` None when there is no answer).
  - `hidden_columns(datasets_root: Path, name: str) -> set[str]` (source names of spec columns
    with `"sensitive": true`).

- [ ] **Step 1: Write the failing tests**: names (`"2014_q4.csv"` → `"2014_q4"`,
  `"Happiness Rank 2015.csv"` → `"happiness_rank_2015"`), a collision (`"a-b.csv"`, `"a_b.csv"`)
  → `ValueError`; `runner_rows` text and order on two synthetic questions; `make_uploads` layout
  and a second call leaving it unchanged; `dabench_submission` for an answered, an unanswerable,
  and a no-answer result; `hidden_columns` on a small `spec.json` written in `tmp_path`.
- [ ] **Step 2: Run them**: fail on import.
- [ ] **Step 3: Implement** reusing `eval.datamate.adapter.ShopContext` and
  `UnsupportedShopError`.
- [ ] **Step 4: Verify**: tests pass, ruff, pyright clean.

### Task 5: Run CLI

**Files:**
- Create: `eval/dabench/run.py`
- Test: `tests/unit/test_dabench.py`

**Interfaces:**
- Consumes: Tasks 1, 3, 4; `eval.datamate.run.{RunConfig, run_questions, eval_routes, eval_client, eval_manifest}`.
- Produces: CLI `python -m eval.dabench.run --set {dev,test,all} [--include-test]
  --datasets-dir D --routes R --output-dir O --max-total-tokens N [--workers 2] [--analysis]
  [--agent graph] [--record] [--dabench-dir]` plus the limit flags the DataMate runner has
  (`--max-iterations`, `--max-seconds`, `--max-tokens-per-question`). Writes the runner's usual
  files; `metrics.json` adds `{"benchmark": "infiagent-dabench", "source_sha", "set"}`.
  `main(argv: list[str] | None = None) -> int`.

- [ ] **Step 1: Write the failing tests**:
  - `test_run_refuses_test_questions_without_the_flag`: `main(["--set", "test", ...])` and
    `--set all` return non-zero with "include-test" in stderr, and a monkeypatched
    `run_questions` is never called.
  - `test_run_passes_dabench_rows_and_writer`: with `run_questions`, `eval_routes`,
    `eval_client` monkeypatched, `--set dev` on a synthetic `DABENCH_DIR` and split file passes
    only dev rows, `submission_fn=dabench_submission`, `analysis=True` in the config when
    `--analysis` is given, and the manifest's limits record `"analysis": True`.
- [ ] **Step 2: Run them**: fail on import.
- [ ] **Step 3: Implement**, mirroring `eval.datamate.run.main` for routes, ledger, manifest,
  runner (`Runner(RunnerConfig(image=..., datasets_root=...))`) and the opener from Task 4.
  No scoring here.
- [ ] **Step 4: Verify**: tests pass; ruff; pyright.

### Task 6: Reformat

**Files:**
- Create: `eval/dabench/reformat.py`
- Test: `tests/unit/test_dabench.py`

**Interfaces:**
- Produces: `REFORMAT_VERSION = 1`; `answer_names(format_text: str) -> list[str]` (regex
  `@(\w+)\[`, order kept, duplicates once); `reformat_messages(format_text: str, names: list[str],
  answer: dict) -> list[Message]`; `reformat_one(llm: LLMClient, format_text: str, answer: dict,
  run_id: str) -> str` (empty string, no call, when `answer["kind"]` is None or
  `"unanswerable"`); CLI `python -m eval.dabench.reformat --run-dir D --routes R [--dabench-dir]`
  writing `reformatted.jsonl` (`{"id", "response", "raw_answer"}`) and `reformat.json`
  (`{"version", "routes", "cost_usd", "calls"}`), costs in `<run-dir>/reformat-ledger.jsonl`.

- [ ] **Step 1: Write the failing tests** (fake `LLMClient` as in the DataMate tests):
  - `test_answer_names_follow_the_format`: `"@mean_fare[v] ... @median[w] @mean_fare[v]"` →
    `["mean_fare", "median"]`.
  - `test_reformat_skips_answers_without_a_value`: kinds None and `"unanswerable"` → `""`, fake
    LLM never called.
  - `test_reformat_never_sends_data_or_labels`: the request's messages contain the format text and
    the answer's value and reason, nothing else from the run (assert the user message equals the
    expected rendering of exactly those three inputs, not prompt wording); temperature 0.
  - `test_reformat_cli_writes_one_row_per_submission` on a run dir with three submissions.
- [ ] **Step 2: Run them**: fail on import.
- [ ] **Step 3: Implement**: system message states the rules from the spec (one `@name[value]`
  line per name, values only from the answer, round or word as the format says, leave a name out
  when its value is absent) and one made-up example; `max_output_tokens` 256.
- [ ] **Step 4: Verify**: tests pass; ruff; pyright.

### Task 7: Score

**Files:**
- Create: `eval/dabench/score.py`
- Test: `tests/unit/test_dabench.py`

**Interfaces:**
- Produces: `extract_answers(response: str) -> dict[str, str]` (official regex
  `@(\w+)\[(.*?)\]`, `dict(zip(...))`); `is_equal(response: str | None, label: str) -> bool`
  (official: string equality, else floats within 1e-6); `miss_kind(labels: list[list[str]],
  response: str, raw_answer: dict) -> str | None` → `None` (correct), `"no_answer"`, `"format"`
  (a label name absent), `"reformat"` (one numeric sub-answer and the raw value rounded to the
  label's decimals equals the label), `"value"`; `score(questions: list[dict], labels: list[dict],
  reformatted: list[dict], split: dict) -> dict` with, per `all` / `dev` / `test`:
  `n`, `accuracy_by_question`, `proportional_by_sub_question`, `accuracy_by_sub_question`,
  `answered_accuracy` (official denominator: non-empty responses only), counts per miss kind,
  `by_concept`, `by_level`, and a 95% Wilson interval for `accuracy_by_question`; plus `"dev_details"`
  (per dev question: id, concepts, level, miss kind, correctness per name). CLI
  `python -m eval.dabench.score --run-dir D [--dabench-dir]` writes `score.json` (everything except
  `dev_details`) and `dev_details.jsonl`.

- [ ] **Step 1: Write the failing tests**:
  - `test_matching_follows_the_benchmark`: `is_equal("No", "no")` False; `("0.50", "0.5")`,
    `("1e-3", "0.001")` True; `(None, "1")` False.
  - `test_extract_takes_the_last_occurrence_and_ignores_prose`:
    `"So: @a[1]\n@b[x] then @a[2]"` → `{"a": "2", "b": "x"}`.
  - `test_missing_responses_count_as_wrong_but_not_in_answered_accuracy`: 2 questions, one
    right, one with `""` → `accuracy_by_question` 0.5, `answered_accuracy` 1.0.
  - `test_miss_kinds`: a missing name → `"format"`; label `"27.83"`, response `@m[27.8]`, raw
    value `27.8346` → `"reformat"`; raw `35.1` → `"value"`; kind None → `"no_answer"`.
  - `test_metrics_match_the_official_definitions`: 2 questions with 1 and 2 sub-answers, 1 of 3
    sub-answers right → proportional and sub-question values as the official functions compute.
  - `test_test_ids_never_appear_in_details_or_score_file`: run the CLI on a synthetic dir where
    split test holds id 7; `dab_7` and `7` as an id appear in neither output file.
- [ ] **Step 2: Run them**: fail on import.
- [ ] **Step 3: Implement**. Labels and questions are read from `--dabench-dir`; nothing else
  in the package opens the labels file.
- [ ] **Step 4: Verify**: `uv run pytest -q` (whole suite), `uv run ruff check .`,
  `uv run ruff format --check .`, `uv run pyright eval/dabench` all clean.

### Task 8: Download, prepare, run (spend gates)

No new code. `R=eval/reports/dabench`.

- [ ] **Step 1 ($0):** `uv run python -m eval.dabench.download` → 257/257 rows, hashes match.
  Then Task 3 Step 5.
- [ ] **Step 2 ($0):** make uploads (`python -c` calling `make_uploads` on the 52 used files, or a
  `--make-uploads` flag added in Task 4 if simpler: builder's call) and rebuild the sandbox image
  (`docker build -f sandbox/Dockerfile -t da-agent-sandbox:dev .`).
- [ ] **Step 3: Ask the user** before preparing: 52 uploads, estimate about $0.15, cap
  `--max-cost 0.30`.
- [ ] **Step 4:** prepare:

```bash
uv run --env-file .env python -m eval.ingestion.prepare --uploads benchmarks/infiagent-dabench/uploads \
  --routes groq:openai/gpt-oss-20b --layout-routes groq:openai/gpt-oss-20b \
  --output-dir $R/prepare --max-cost 0.30 --workers 4
```

  Expected: a summary per upload; count failures. A failed test-side upload: read only its error
  and build report, fix the harness if it is the harness, otherwise its questions count as not
  correct.
- [ ] **Step 5: Ask the user** before the run: 257 questions, estimate about $0.70 (agent) plus the
  reformat, the prepare cost from Step 4.
- [ ] **Step 6:** run, then reformat, then score:

```bash
uv run --env-file .env python -m eval.dabench.run --set all --include-test --agent graph --analysis \
  --routes groq:openai/gpt-oss-20b --datasets-dir $R/prepare/datasets --output-dir $R/run-1 \
  --max-total-tokens 20000000 --workers 2 --record
uv run --env-file .env python -m eval.dabench.reformat --run-dir $R/run-1 --routes groq:openai/gpt-oss-20b
uv run python -m eval.dabench.score --run-dir $R/run-1
```

  If provider failures stop the run, re-run the same command (it resumes); report the count.
- [ ] **Step 7: Parity, once.** Read `eval_closed_form.py` and `utils/utils.py` of the pinned
  commit (fetched into the scratchpad by the same URL), write a responses file
  (`{"id": <int>, "response": ...}`) from `reformatted.jsonl`, run the official script with
  `python -I` from a separate directory on the labels in `DABENCH_DIR`. Its accuracy by question
  must equal our `answered_accuracy` on `all` to four decimals. Record both.

### Task 9: Report

**Files:**
- Modify: `docs/eval/README.md` (section "InfiAgent-DABench, a second benchmark (2026-12-23)";
  remove "The benchmark covers one domain" from Caveats or point it to the new section),
  `docs/progress.md`
- Create: `docs/adr/0063-dabench-second-benchmark.md`, `docs/learning/36-dabench.md` (Vietnamese)

- [ ] **Step 1:** README section as the spec's Report part: settings (route, `--analysis` on and
  that the DataMate headline runs had it off, source commit, manifest version, reformat version),
  accuracy by question for all / dev / test with n and the Wilson interval, the paper's rows
  (gpt-4-0613 78.99, gpt-3.5-turbo-0613 60.70, qwen-72b-chat 59.92, claude-2.1 47.47, and the
  best 7B model in the table) with the protocol differences, per concept and level, miss kinds
  (no answer / format / reformat / value), questions naming a hidden column (Task 4's
  `hidden_columns` per dataset, matched case-insensitively against each question's text, counted
  per split), cost, latency,
  parity result. Dev audit by cause (read dev traces only), aggregates and made-up examples.
- [ ] **Step 2:** ADR 0063: the decision (second benchmark, eval-only adapter, split by file,
  test aggregates only, labels read only by the scorer, reformat frozen per version) and its
  consequences.
- [ ] **Step 3:** Learning note 36 in Vietnamese: why a second benchmark, why split by file, why a
  reformat step, what the number says and does not say.
- [ ] **Step 4:** `docs/progress.md`: a "Next step" entry with the headline and cost; spend total
  updated; under 60 lines.
- [ ] **Step 5:** Tell the user the result and the cost. Commit only when asked.
