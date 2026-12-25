# 0063: InfiAgent-DABench as a second benchmark, through an eval-only adapter

**Status:** Accepted, 2026-12-23. Builds on [0036](0036-metric-definitions.md) and the eval
harness (ADRs 0038–0044). Design: [DABench eval](../design/2026-12-23-dabench-eval.md), plan:
[DABench eval plan](../design/2026-12-23-dabench-eval-plan.md).

**Context:** DA-Agent claims to analyse any uploaded CSV, Excel, or SQLite file. Every score so
far came from one benchmark in one domain, Vietnamese shop sales (DataMate), and the eval README
said so. A public benchmark from other domains, with published numbers for known models, shows
how the agent does on data it was never built for.

InfiAgent-DABench (ICML 2024) has 257 validation questions on 52 English CSV files from GitHub,
with public answers in a closed `@name[value]` format. Its leaderboard ranges from gpt-4-0613
(78.99%) down to small open models. Its agents run Python, and a gpt-3.5 step reformats each
response before exact matching.

**Decision:**
- **An eval-only adapter.** Everything lives in `eval/dabench/`: download, split, adapter, run,
  reformat, and score. Nothing changes in `src/` or `web/`. The only shared change is an optional
  submission writer in `eval.datamate.run.run_questions`. The default writer still produces
  DataMate's format, and DABench keeps the answer's `reason` for the reformat.
- **Pinned, downloaded data.** The source is commit `3d6c4a7`, and the question and label files
  are checked by sha256. The data goes to `benchmarks/infiagent-dabench/`, which is gitignored
  (CC BY-NC 4.0). The download refuses archive paths that leave the target directory, and no code
  from the InfiAgent repository runs, except its scorer once for parity.
- **The generic upload pipeline.** Each CSV is uploaded as a user would upload it, with no
  description. The agent runs unchanged: `--agent graph --analysis` on Groq `gpt-oss-20b`, with
  the default limits.
- **Split by file, fixed before any result.** Seed 20261223. Test gets whole files until it holds
  at least 128 questions: 26 files and 139 questions, against 118 in dev. With a split by file,
  a fix tuned on dev cannot learn a test file's quirks.
- **Test results are aggregates only.** Test traces, answers, and per-question outcomes are never
  read.
  - Only `score.py` reads the labels, and it writes per-question details for dev only.
  - The one exception is a harness failure. A test file's ingestion error, its build report, and
    the error kind of a failed test question may be read to fix the harness, never an answer or
    a trace.
- **A reformat step, frozen per version.**
  - One call per answered question turns the agent's answer (kind, value, reason) into
    `@name[value]` lines, following the question's format text.
  - It sees no data and no label, so it cannot compute an answer. An abstention gets an empty
    response and no call.
  - The version is fixed before the first score. A later version is scored on dev, or its test
    number is labelled a re-run.
- **Every question counts.** The headline is accuracy by question over all 257. A question with
  no answer counts as not correct. The official script instead drops empty responses from its
  denominator, so its figure is reported next to ours as "accuracy on answered".
- **Misses by kind.** The scorer labels each miss as no answer, format (a name missing), reformat
  (the raw value rounds to the label), or value. A score that only measures formatting then
  cannot pass as analysis.

**Consequences:**
- **First run (2026-12-23, $0.442 including preparation).**
  - Accuracy by question was 38.9% (100/257, 95% interval 33.2–45.0%): dev 41.5%, test 36.7%.
  - Accuracy on answered was 57.1%, which equals the official script's figure on the same
    responses.
  - That sits between gpt-3.5 (60.7%) and mistral-7b (38.7%) on the paper's table, with the
    protocol differences listed in the [eval README](../eval/README.md).
- **The benchmark found ingestion faults** that DataMate never showed:
  - x.yyy numbers read as thousands, value by value: all 66 such columns, in 21 of 52 files;
  - date formats left NULL in 11 files;
  - dropped duplicate rows that move statistics.

  These affect real users, not just the benchmark. Fixing them is a separate project, tuned on
  dev.
- **Where the tools end.** Distribution questions scored 17% and machine learning 0%. The agent has
  no normality tests and no model training. This is a product decision, not a bug.
- **Reformat version 1 was too short.** Its 256-token cap left 8 answered questions with an
  empty response. It stays frozen for the first numbers.
- **Cost.** About $0.0013 per question, and $0.34 for a run of all 257.

**Rejected:**
- **Code maps the answer to the names in order.** This is cheap and deterministic, but it
  guesses order and rounding, so it would mark right answers wrong.
- **The agent writes `@name[value]` itself.** That puts the benchmark's format into the product's
  answer, and it measures format-following more than analysis.
- **A Python tool for the agent to match the paper.** That is a product change, and out of scope
  for a measurement.
- **A split by question.** Dev and test would share files, so a fix tuned on dev would leak into
  test.
