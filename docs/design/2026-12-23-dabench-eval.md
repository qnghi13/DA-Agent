# Does the agent generalize? InfiAgent-DABench as a second benchmark

Date: 2026-12-23. Status: design (a project).

## Intent

DA-Agent claims to analyse any uploaded CSV, Excel, or SQLite file, but every score so far comes
from one benchmark in one domain: Vietnamese shop sales (DataMate). The eval README says so in its
caveats. This project adds a public benchmark from other domains, so the portfolio can show how the
unchanged agent does on data it was never built for, next to published numbers for known models.

[InfiAgent-DABench](https://github.com/InfiAgent/InfiAgent) (ICML 2024) has 257 closed-form
questions on 52 CSV files gathered from GitHub, one file per repository, across finance, health,
demographics, energy, transport, media, science, and others. Its answers are public for this
validation set. The paper's leaderboard (accuracy by question, every sub-answer right) includes
gpt-4-0613 78.99%, gpt-3.5-turbo-0613 60.70%, qwen-72b-chat 59.92%, claude-2.1 47.47%, and many
open models. Those models run Python in a sandbox, and a gpt-3.5 step reformats each response into
the answer format before exact matching.

## Goals

- One measured run of the current agent on all 257 questions, scored with the benchmark's own
  matching rules, reported overall, per split, per concept, and per level, with the cost.
- A split by CSV file into dev and test, fixed before any result is seen, so later work can tune on
  dev and report test honestly.
- An audit of the dev misses by cause, as input for a later project. Test misses are never read.

## Non-goals

- No change to `src/`, the graph, prompts, tools, ingestion, or the sandbox. Fixing what the run
  finds is a later project, decided from the dev audit.
- No Python execution tool for the agent. The agent keeps SQL (DuckDB) and its `analyze` kinds,
  so questions that need t-tests, Shapiro-Wilk, or model training show where its tools end.
- No submission anywhere: the test answers of the full benchmark are closed and unused.

## Anti-goals

- Benchmark-specific code or wording in `src/` or `web/`. Everything lives in `eval/dabench/`.
- Reading any test-split question's trace, answer, or outcome. Test results leave the scorer only
  as aggregates. Harness failures are the exception (builder's call): a test file's ingestion error
  and build report, and the error kind of a failed test question, may be read to fix the harness,
  never its answer or its trace.
- Publishing benchmark data (CC BY-NC 4.0) in a commit, an image, or `docs/`: examples in docs are
  made up, and only question ids and file names are committed.
- A score that measures formatting rather than analysis without saying so: the report separates
  format failures from wrong values.

## Constraints

- Source pinned to InfiAgent commit `3d6c4a7` (2025-05-29), folder `examples/DA-Agent/data`:
  `da-dev-questions.jsonl` (257 rows: `id`, `question`, `concepts`, `constraints`, `format`,
  `file_name`, `level`), `da-dev-labels.jsonl` (257 rows: `id`, `common_answers` as
  `[[answer_name, answer], ...]`), `da-dev-tables/` (68 CSV files, 52 used, at most 2.3 MB).
- Code Apache-2.0, data CC BY-NC 4.0: usable for this non-commercial eval, not redistributable.
- Only the scorer reads `da-dev-labels.jsonl`, as with `train/answers.jsonl`. The agent, the
  reformat step, and the sandbox never see labels.
- Downloaded files are untrusted: the download keeps them in their own directory and no code from
  the InfiAgent repository runs, except its scorer once as a parity check (below), read first.
- Route and limits as the DataMate runs: Groq `openai/gpt-oss-20b`, `--agent graph`, the same
  per-question limits. One run (user, 2026-12-23).
- **`--analysis` on**, as the product's API default (`analysis=True`): the run measures what a
  user gets (user, 2026-12-23). The DataMate headline runs (+53, +67, +76) had it off, so the report
  says the two setups differ.
- Ask the user before any step that calls a real model, with an estimate.

## Approaches to answer formatting (the main decision)

The benchmark matches `@answer_name[value]` strings exactly (or floats within 1e-6), and 117 of
257 questions have two or more sub-answers, some of them words ("linear", "not normal").

- **A. A reformat call, as the benchmark's own pipeline does (picked, user 2026-12-23).** After the
  agent answers, one model call turns the agent's answer and reason into `@name[value]` lines
  following the question's format text. It never sees the data, so it cannot compute an answer.
  Closest to the published protocol, and the raw answer is kept, so format failures are measurable.
- B. Code maps the agent's list or table to the names in order and rounds by the format text.
  Cheap and deterministic, but it guesses order and rounding and would mark right answers wrong.
- C. The agent writes `@name[value]` itself as text. Puts the benchmark's format into the agent's
  answer and measures format-following more than analysis.

## Design

### Layout

```
eval/dabench/
  download.py   fetch the pinned commit's data folder into DABENCH_DIR
  splits.py     make and load splits.json (by CSV file)
  splits.json   committed: seed, source commit, files and question ids per split
  adapter.py    benchmark rows -> runner question rows, uploads, prepared-dataset opener
  run.py        CLI: prepare uploads, run the agent through run_questions, reformat
  reformat.py   the reformat call and its parser
  score.py      the benchmark's matching rules and metrics; dev details, test aggregates
```

`DABENCH_DIR` defaults to `benchmarks/infiagent-dabench/` at the repo root, added to `.gitignore`.

### Download

`python -m eval.dabench.download` fetches the archive of commit `3d6c4a7` from GitHub, extracts
only `examples/DA-Agent/data/` into `DABENCH_DIR`, and checks the two JSONL files by sha256 and row
count (257 each). It refuses to overwrite a directory whose files differ. Nothing in it is
executed or imported.

### Split

By CSV file, so no file's questions fall on both sides (questions on one file share columns and
patterns). `random.Random(20261223).shuffle(sorted(used_files))`, then files go to test in that
order until test holds at least 128 questions; the rest is dev. Written once to
`eval/dabench/splits.json` and never regenerated; a test checks that loading it reproduces the
same ids from the pinned data.

### Questions and uploads

- Each used CSV is one upload, `<DABENCH_DIR>/uploads/<dataset>/<file_name>`, where `<dataset>` is
  the file stem lowercased with non-alphanumerics replaced by `_` (unique; checked). Prepared with
  the existing `eval.ingestion.prepare` (spec proposal, build, sandbox), with no description and no
  extra files, and with `--layout-routes` on the same route, as the product worker passes a layout
  model on upload (builder's call). Whatever ingestion decides (personal data hidden by code, ADR 0053; rows excluded)
  stands: it is product behaviour, and the report counts questions that name a hidden column.
- Each question becomes a runner row: `id` `dab_<id>`, `business_id` `<dataset>`, `as_of_date`
  `2024-01-10` (the paper's release; no question is relative to today), and `question`:

  ```
  <question>

  <constraints>

  Answer format: <format>
  ```

  No documents. The agent sees the format text, as the paper's models do.
- `run.py` calls `eval.datamate.run.run_questions` with an opener over the prepared datasets
  (`SandboxDataset.open`, no documents) and writes the usual `results.jsonl`, `submission.jsonl`,
  `metrics.json`, and manifest. Sets: `dev`, `test`, `all`. Running `test` or `all` needs
  `--include-test`, and logs that it touches test questions.

### Reformat

`reformat.py`, a separate step over a finished run (`python -m eval.dabench.reformat RUN_DIR`), so
it can be re-run or changed without re-running the agent:

- Input per question: the format text, the answer names parsed from it with the benchmark's regex
  `@(\w+)\[`, and the agent's final answer (kind, value as JSON, reason). No data, no question
  trace, no label.
- One call on the run's route, temperature 0, asking for exactly one `@name[value]` line per answer
  name, taking values only from the given answer, rounding or wording them as the format requires,
  and leaving a name out when the answer does not contain its value. The prompt carries one
  made-up example (the paper's reformat prompt is one-shot).
- An abstention, an `unanswerable`, or no answer gets an empty response and no call.
- Output `reformatted.jsonl`: `{id, response, raw_answer}`; cost in the run's ledger.
- **Frozen before the first score** (builder's call): the prompt and its example get a version
  recorded in `reformatted.jsonl`'s config and the report. The reported test and all numbers use
  version 1. A later version is scored on dev only, or its test number is labelled a re-run.
- The reformat needs the answer's `reason`, which `to_submission` drops for most kinds, so
  `run_questions` gains an optional submission writer (DataMate default unchanged) and the
  DABench run keeps kind, value, and reason per question (builder's call).

### Score

`score.py` reimplements the benchmark's rules: extract `@(\w+)\[(.*?)\]` pairs, and a sub-answer
is right when the string equals the label or both parse as floats within 1e-6. Metrics as the
paper and its repository define them: **accuracy by question** (all sub-answers right; the
leaderboard number), proportional by sub-question, and accuracy by sub-question. Also, our own
outcome counts: answered, abstained or unanswerable, and for each wrong question whether a name
was missing from the response (format) or a value differed (value).

- **Rounding or wording, not analysis** (builder's call): for a wrong question with one numeric
  sub-answer, the scorer checks whether the raw agent value, rounded to the label's decimals,
  equals the label. Such questions count as `reformat` failures, apart from `format` (name missing)
  and `value`. This runs in the scorer, so it covers test as an aggregate.
- **Every question counts** (builder's call): a skipped shop, a failed or stopped question, and an
  abstention stay in the 257 and score as not correct, as the paper's accuracy needs. Resuming a
  run to retry provider failures (`llm_error`) is still one run; the report gives the count.
- Breakdowns by split, by concept (a question counts in each of its concepts), and by level.
- Per-question details are written only for dev ids. For test, only aggregates leave the scorer.
- Parity check, once: the repository's `eval_closed_form.py`, read before running, scores the same
  responses file; its accuracy must equal ours to four decimals.

### Run plan

1. Download, split, prepare the 52 uploads. Estimate first; spec proposals were about $0.003 per
   shop on DataMate, so about $0.15 here.
2. One agent run on `all` (257), then reformat. Estimate about $0.0025 per question for the agent
   and well under $0.001 for the reformat, about $0.70 in all. This first run is the untuned
   number on the full validation set, comparable in protocol (not in model or tools) to the
   paper's leaderboard.
3. Score; audit dev misses by cause from traces; report.

### Report

A section in `docs/eval/README.md`: settings (route, commit, manifest version, source commit), the
table of accuracy by question for all / dev / test with a 95% interval (binomial, n), the
paper's leaderboard rows for comparison with the differences stated (model, SQL instead of Python,
reformat by the same model instead of gpt-3.5), per-concept and per-level accuracy, format against
value failures, questions on hidden columns, cost, latency. The dev audit by cause, aggregates and
made-up examples only. A learning note in Vietnamese (`docs/learning/36-...`), and an ADR for the
benchmark adapter and its rules (test aggregates only, labels read only by the scorer).

## Left to the builder

The reformat prompt's wording and its made-up example; the dataset name rule's edge cases; the
CLI flag names beyond those given; the report's table layout; how the opener and the run reuse
`eval.datamate.run` (import, or a small shared helper in `eval/` if an import would pull DataMate
rules in).
