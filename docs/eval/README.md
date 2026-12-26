# Evaluation results

Aggregates only. Raw runs stay in `eval/reports/` (gitignored), because they hold answers and cell
values. How the evaluation works is in [plan §3](../plan.md#3-evaluation).

## Setup

- **Data:** the DataMate benchmark from challenge.zalo.ai, 30 Vietnamese retail shops with messy xlsx, csv, and SQLite
  files, and 3,000 questions with typed answers. The core has no DataMate-specific code. An
  adapter in `eval/datamate/` turns the agent's answer into the benchmark format. The data is
  used for non-commercial, educational purposes under the challenge's rules and is not included
  or redistributed here: no rows, questions, rulebook text, or answers are in the repository.
- **Scoring:** +1 correct, −1 wrong, 0 abstained, so a wrong answer costs more than no answer. A
  separate scorer process is the only code that reads the answers.
- **Splits** (`eval/splits/splits.json`, fixed seed): 24 dev shops and 6 holdout shops,
  balanced by data completeness and file format. Shops read closely during design stay in dev.
  - `regression`: 150 dev questions, stratified by answer type and spread across shops. `smoke`
    (30) is nested in it.
  - `holdout`: 150 questions, 25 from each holdout shop, drawn from question ids only. It ran
    once, at the end, after all tuning.
- **Pipeline:** each shop's files are uploaded with the benchmark's file conventions as the
  description. The model proposes a dataset spec, code builds it in a sandbox, and evals approve
  it without review. The agent then answers with SQL in a sandbox.
- **Agent:** the LangGraph workflow (plan, tool loop, code verification, repair, abstain) on
  Groq `openai/gpt-oss-20b`, at most 60,000 tokens per question.

## Final results (2026-11-09)

| Set | Questions | Correct | Wrong | Abstained | Score | Cost | Latency p50 / p95 |
|---|---|---|---|---|---|---|---|
| `regression` (dev) | 150 | 93 (62%) | 40 (27%) | 17 (11%) | **+53** | $0.378 | 7.2 s / 19.9 s |
| `holdout` | 150 | 90 (60%) | 46 (31%) | 14 (9%) | **+44** | $0.304 | 5.9 s / 15.6 s |

- **Holdout is close to dev.** The score per question is 0.29 on holdout against 0.35 on dev. The
  standard error of each is about 0.07, so the gap is within noise. The work on dev shops did not
  overfit them in a way this sample can detect.
- **Cost:** about $0.002–0.0025 per question, with about 5 model calls and 30,000 tokens.
- **Preparing the 6 holdout shops** (spec proposals, builds, all in the sandbox) cost $0.016. All
  6 built, with every typed value parsed.
- **Stops on holdout:** 136 answered, 8 invalid tool calls, 4 iteration limits, 2 token budgets.
- **Wrong answers** are mostly a wrong value (39 of 46), not a wrong format (7).
- **Weak spots:** table answers (0 of 3 correct on holdout) and lists (6 of 13).

## How the score moved during development

On `bootstrap` (30 questions from one dev shop) unless noted. One run each, so differences of a
few points are noise: the model varies from run to run.

| Run | Change | Correct / wrong / abstained | Score |
|---|---|---|---|
| A | Tool loop on the original SQLite file | | −5 |
| B | Same, on data ingested from the raw files, in the sandbox | 3 / 14 / 13 | −11 |
| B4 | Code removes proven double entries during ingestion | 16 / 3 / 11 | +13 |
| B5 | Row descriptions in `describe_dataset`, status guidance in the prompt | 18 / 4 / 8 | +14 |
| S1 | B5 on `smoke` (30 questions, 19 shops), $0.06 | 13 / 6 / 11 | +7 |
| B7 | LangGraph workflow with plan, verify, and repair | 18 / 7 / 5 | +11 |
| S3 | B7 on `smoke` | 18 / 7 / 5 | +11 |
| B8 | B7 with every verification check | 17 / 7 / 6 | +10 |
| Final | Final code; the `smoke` questions inside the `regression` run | 20 / 6 / 4 | +14 |

On this shop, the largest change came from data preparation, not from the agent: removing double
entries that code can prove took correct answers from 3 to 16 of 30 and wrong ones from 14 to 3.
That is one shop with many double entries, so it shows what clean data can be worth, not an
average. The graph matched the simpler loop's total across three
sets (+31 each) for about 13% more tokens. It is kept for checkpoints, resumption, and
verification routing, not for score.

## Baseline: one-shot text-to-SQL (2026-11-24)

What the agent adds over a plain prompt ([ADR 0048](../adr/0048-oneshot-baseline.md)): the
model reads the schema, the whole rulebook, the date, and the question, writes one query, and
answers from its result. Two calls, no retry, no verification. It runs on the same prepared
datasets, so it already has the data preparation that moved the score most. Groq
`gpt-oss-20b`, `regression`, one run.

| Run | Correct | Wrong | Abstained | Score | Cost | Mean latency |
|---|---|---|---|---|---|---|
| One-shot baseline | 76 (51%) | 36 (24%) | 38 (25%) | +40 | $0.148 | 4.9 s |
| Agent, current code (same day) | 98 (65%) | 37 (25%) | 15 (10%) | **+61** | $0.331 | 11.7 s |
| Agent, `final-regression` (2026-11-09) | 93 (62%) | 40 (27%) | 17 (11%) | +53 | $0.378 | 9.1 s |

- **The agent adds +21.** That is about 2 standard deviations of the difference between two
  single runs (about 10 points on 150 questions, from the pass^k runs), so likely real, though one
  run each. The agent costs 2.2 times as much per question.
- **Most of it is coverage:** the agent answers 135 questions, the baseline 112. When they answer,
  73% of the agent's answers are right against 68% of the baseline's.
- **Why the baseline abstains:** 36 of its 38 abstentions are turns without a usable call, 33 of
  them on the answer turn. Offered only `submit_answer`, the model called another tool, which
  Groq rejects as malformed (23), or replied in text (10): it wanted another query. A recorded
  rerun confirmed it: 23 of its 24 rejected calls were `run_sql`. The agent's extra turns
  recover these.
- **Where the gap is:** numbers (+21 against +37) and lists (6 abstained against 4). Percentages,
  dates, and text score about the same.
- **What it means:** with prepared data and the rules in the prompt, one query already gets two
  thirds of the agent's score. The agent earns the rest mostly by answering more questions, and
  it is also what makes runs resumable and checked.
- **Current code against `final-regression`:** +61 against +53, within the noise of one run each.
  The changes since (code-computed periods, shorthand expansion, answer language of ADR 0047)
  show no harm on this set.

## Garbled tool calls (2026-11-24)

[ADR 0049](../adr/0049-garbled-tool-calls.md): when Groq rejects a call whose name is an offered
tool with `gpt-oss` format tokens attached (`submit_answer<|channel|>commentary`), code reads it
back as that tool's call, and a malformed call is retried once within its turn. Same code
otherwise, same day, `regression`, one run each, recorded.

| Run | Correct | Wrong | Abstained | Score | Stopped on a malformed call | Calls | Cost |
|---|---|---|---|---|---|---|---|
| Agent, before | 98 | 37 | 15 | +61 | 7 | 797 | $0.331 |
| Agent, after | 102 | 35 | 13 | **+67** | 2 | 747 | $0.280 |
| One-shot baseline, before | 76 | 36 | 38 | +40 | 25 | 263 | $0.148 |
| One-shot baseline, after | 75 | 33 | 42 | +42 | 24 | 263 | $0.137 |

- **The mechanism works:** 64 calls were read back in the agent run, runs stopped on a malformed
  call fell from 7 to 2, and the run used 50 fewer model calls (6%).
- **Not from this change:** the agent run also cost 15% less and its mean latency fell from 11.7 s
  to 9.1 s, but the baseline, which this change did not touch, cost 7% less and ran 24% faster the
  same day. Most of that is Groq's load at the time, not the fix.
- **The score:** +6 is within run-to-run noise (about 10 points), so the gain is the stops and
  calls above, not a score claim.
- **The baseline gains nothing:** its rejected calls are a real wish for another query, not a
  garbled name, and it does not get the retry, which is agent behaviour.
- **Still rejected in the agent run (29):** `json` 8, arguments that are not JSON 7, unparsable
  output 6, `run_sql` not offered 4, `answer` 2, others 2. Most were saved by the retry.

## Self-hosted model on one GPU (2026-11-13)

The challenge allows no hosted model, so the agent also runs on an open-weight model served
locally ([GPU runbook](gpu.md)): vLLM 0.33.0, `google/gemma-4-12B-it` in bf16 on one RTX 5090,
with batch-invariant inference. A preflight checked the server first: tool calls parse, and one
prompt gets the same answer alone and in a busy batch. Then `regression` on the same prepared
datasets, 3 questions at a time, one run.

| Run | Correct | Wrong | Abstained | Score | Model cost |
|---|---|---|---|---|---|
| Gemma 4 12B on one RTX 5090 | 99 (66%) | 43 (29%) | 8 (5%) | +56 | none (GPU time) |
| Groq `gpt-oss-20b`, later the same day | 97 (65%) | 41 (27%) | 12 (8%) | +56 | $0.27 |
| Groq `gpt-oss-20b`, `final-regression` (2026-11-09) | 93 (62%) | 40 (27%) | 17 (11%) | +53 | $0.378 |

- **A 12B model matches the hosted 20B one** on this set: the same score as the Groq run of the
  same day, which used about the same number of model calls per question (4.4). One run each,
  so this is a match within noise, not a win.
- **It abstains less and errs more:** 8 abstentions against 12, 43 wrong against 41.
- **Time:** 150 questions took 27.5 minutes of wall time, about 11 seconds per question with 3
  at a time.
- **Not measured yet:** the second GPU, a 4-bit model, and the code changes since.

## Metric definitions (2026-11-15)

What saved definitions ([ADR 0036](../adr/0036-metric-definitions.md)) change, on 20 `regression`
questions in 8 dev shops: 13 that `final-regression` got wrong and that ask for a metric a
definition covers (revenue, order count, cancelled orders), and 7 it got right, to catch harm.
Twelve definitions were read from correct `final-regression` answers to generic questions
("revenue in July?"), named as a shop owner would, and never from answers or holdout shops. A
question never reads a definition saved from its own answer. Both runs: graph agent, Groq
`gpt-oss-20b`, `datasets-dev`, `--metrics-file` only in the second.

| Run | Correct | Wrong | Abstain | Score | Cost |
|---|---:|---:|---:|---:|---:|
| Without definitions | 9 | 8 | 3 | +1 | $0.048 |
| With definitions | 12 | 5 | 3 | +7 | $0.047 |

Six questions improved and two got worse. Neither regression read a definition: one hit Groq's
`functions.submit_answer` tool-name error, the other used none. In 11 of 20 answers, code found a
saved definition in the SQL. Three still-wrong answers used one and failed elsewhere (a grouping
column that does not exist, which customer to rank). One run each, so +6 is a direction, not a
measurement; the standard eval reads no memory and is unchanged.

## Run-to-run noise: pass^k (2026-11-20)

`smoke` (30 questions) run 3 times on the same code (`eval.datamate.passk`, ADR 0040), Groq
`openai/gpt-oss-20b`, graph agent, $0.205 in all.

| Run | Correct | Wrong | Abstained | Score |
|---|---|---|---|---|
| 1 | 20 | 4 | 6 | +16 |
| 2 | 18 | 6 | 6 | +12 |
| 3 | 16 | 6 | 8 | +10 |

- **Score:** mean +12.7, standard deviation 3.1, range +10 to +16, on the same code.
- **pass^3** (right in all 3 runs) 50%, **pass@3** (right at least once) 67%, mean accuracy 60%.
  5 questions are flaky (right in some runs only), 3 always wrong, 4 always abstained.
- **What it means:** the difference between two single runs has a standard deviation of about
  3.1 x 1.41 = 4.3 points on 30 questions. A change measured with one run each needs about +9
  points on `smoke` to be told from noise at two standard deviations. Earlier single-run gains of a
  few points on 20 to 30 questions (such as metric definitions, +1 to +7) are within this noise.
  Changes after the model can be measured without it by replay (ADR 0039).

## Caveats

- One model, one run per set. Run-to-run variance of `gpt-oss-20b` is several points on 30
  questions.
- DataMate covers one domain. The ingestion pipeline was also checked on 5 synthetic uploads (a
  clinic, English headers, clean names, note rows, totals above the data) for row exclusion only,
  without answer scoring. A second benchmark in other domains is
  [InfiAgent-DABench](#infiagent-dabench-a-second-benchmark-2026-12-23).
- The first holdout launch pointed at the wrong datasets directory, so every shop failed to open
  and no question ran: no model call, and no change before the real run. The eval runner now
  fails such a run instead of scoring it.

## Spend

The whole project, from the first baseline to the final runs, cost about $2.59 in model calls,
plus $0.095 for the metric definitions check.

## Status groups (2026-11-30)

[ADR 0057](../adr/0057-status-groups.md): one model call after the build labels the values of
transaction status columns. Scored on the 24 dev shops against hand labels written before any
run (`eval/ingestion/status_labels.py`; the labels hold cell values and are not committed).

| Run | Values right | Status columns found | Other columns grouped | Calls | Cost |
|---|---|---|---|---|---|
| `gpt-oss-20b`, run 1 | 115 / 115 | 24 / 24 | 0 / 82 | 24 | $0.0038 |
| run 2 | 115 / 115 | 24 / 24 | 0 / 82 | 24 | $0.0038 |
| run 3 | 115 / 115 | 24 / 24 | 0 / 82 | 24 | $0.0038 |

Every column got the same mapping in all three runs. The label definitions were written knowing
these shops, so this is a ceiling on familiar data. No agent eval has run with the groups yet.

Public test v2, the eight new shops (not used for the design; labels written before any run):
21 candidates, 3 states, two of them note columns that name only exceptions.

| Run | Values right | Status columns found | Other columns grouped | Cost |
|---|---|---|---|---|
| First version, runs 1–3 | 15, 15, 4 of 15 | 3, 3, 1 of 3 | 0 / 18 | $0.0066 |
| Empty replies asked again, runs 4–6 | 15, 14, 14 of 15 | 3 / 3 each | 0 / 18 | $0.0060 |
| Blank cells labelled, runs 7–9 | 16, 17, 17 of 17 | 3 / 3 each | 0 / 18 | $0.0045 |

Run 3 lost a shop to two empty replies in a row. Runs 5 and 6 labelled "bom hàng" (a customer
refusing a cash-on-delivery parcel) `returned` instead of `cancelled`. Run 7 left one note
column's blank cells unlabelled. Dev after the blank change: 115 / 115 in three runs ($0.0169).

## Data fixes from the miss audit, on `regression` (2026-11-30)

One run of `regression` after spelling merges (ADR 0056), status groups (ADR 0057), and value
hints (ADR 0058), on the dev shops rebuilt from saved specs with groups ($0 to prepare). Same
settings as the +67 run of 2026-11-24 (graph agent, Groq `gpt-oss-20b`, 2 workers). Other
changes merged since that run (fixed analyses off, layouts with no dev family flagged, fill-down
hints for proposals only) do not change these datasets or prompts.

| Run | Correct | Wrong | Abstained | Score | Calls | Cost |
|---|---|---|---|---|---|---|
| Before (2026-11-24) | 102 | 35 | 13 | +67 | 747 | $0.280 |
| After | 108 | 32 | 10 | **+76** | 717 | $0.312 |

- **One run each:** +9 is at the edge of run-to-run noise (about 10 points), so it is not a score
  claim on its own. What supports it is where the changes landed.
- **130 of 150 questions** filtered on a `_group` column.
- **17 questions gained** (13 wrong to right, 4 abstained to right). Most are misses the audit
  traced to these causes: product names written several ways, statuses meaning done or
  cancelled written several ways, and values found through a hint.
- **11 questions lost** (8 right to wrong, 3 right to abstained). Read one by one, none comes
  from a wrong group or a wrong hint: two give the right number with the wrong answer type, one
  wrote the right grouped query and submitted an unfiltered one, and the others are a different
  formula, a different date bound, or a budget stop.

## Schema facts and answer guards, $0 checks (2026-11-30)

ADR 0059. The checks below need no model call. No agent run has been made with this change yet.

**Miss audit of the +76 run** (42 not correct, by cause):

| Cause | Questions |
|---|---|
| Multi-step balance as of a day (debt, stock, batch, purchase price) | 9 |
| Question reading (a period, a typo, an unaccented name) | 7 |
| Revenue convention (line totals, whole order out on any return) | 6 |
| Units and conversion | 3 |
| Shift ("ca sáng") | 3 |
| Right value, wrong answer kind | 3 |
| Answerable or not (a filter dropped, a column missed in another table) | 3 |
| Grain: order lines counted as orders | 2 |
| Walk-in customer ranked | 2 |
| Submitted the result of another query | 2 |
| Timestamp bound that drops a day | 1 confirmed, 3 with the replay below |

The revenue cases do not match any status filter, including all four status filters tested. The
benchmark defines revenue its own way, so this is a convention, not a misread. It belongs to saved
metric definitions (ADR 0036), not to core code.

**Frequent values** in `describe_dataset`:

| Set | Flagged | Expected | Other columns flagged |
|---|---|---|---|
| Dev, 24 shops | 12 | 12 | 0 |
| Public test v2, 8 shops | 2 | 2 | 0 |

- **What was flagged:** walk-in customers, written one way in 8 dev shops and three ways in 4 dev
  shops and both v2 shops.
- **Rule chosen on both sets:** the first rule (10 times the second value) found 8 of 12 dev shops
  and 0 of 2 v2 shops.

**Schema size:** +6% on dev, +5% on v2, plus the guide.

**Replay of the +76 run:**

| Guard | Flagged | Not-correct questions among them | Correct answers touched |
|---|---|---|---|
| Timestamp note | 13 of 385 saved queries, in 3 questions | 3 of 3 | 0 |
| Number to a percent question | 1 | 1 of 1 | 0 |
| Text shaped as a date | 2 | 2 of 2 | 0 |

## Balance analysis, $0 checks (2026-12-01)

ADR 0060. No agent run has been made with this change yet.

**Expressiveness:** movement queries written by hand for 4 of the 8 balance misses of the +76 run,
run through `balance` in process on the dev builds. Each one gives the expected answer:

| Question | Result |
|---|---|
| Customers owing at a day | match |
| Top 3 debtors | match: ids and amounts |
| Debt by age (0-7, 8-15, over 15) | match: all three buckets |
| The batch nearest expiry that still has stock | match |

This shows the analysis can express these questions. It does not show the model writes the queries.

**Question set `balance`:**

- 30 dev-shop questions from 13 shops, at most 3 per shop, none in another set.
- About 13 on debt, 13 on stock, and 4 on batches and expiry.
- Chosen by text: debt or stock terms, without collection or repayment terms, since those are
  flows within a period.

Next: one run before and one after on this set, graph agent with `--analysis` (ask first).

## Insight cards on the synthetic shop, $0 (2026-12-01)

ADR 0061. Roles are written by hand in `eval/analysis/spec.json`: revenue = `amount`, split by
branch, category, and channel, with every status counted. The build-only run computes the cards
with no model call.

| Planted effect | Card |
|---|---|
| October falls against September, carried by Q1 | change, -12%, Q1 leads |
| A spike on 2026-02-21 (inside the last 365 days) | unusual days: 2026-02-21 only |
| Drinks grow every month | none: v1 scans the total, which has no clear trend |
| Every December sells more | none: the seasonal days score z 3.5 to 5, under the card's 6 |

No card was wrong. The real roles step has not run yet. Running it on the synthetic shop and the 24
dev builds costs about $0.10 (ask first).

## Deep analysis on the synthetic shop (2026-12-01)

`eval/analysis/deep.py`, 5 open questions, Groq `gpt-oss-20b`; expectations written before run 1
from the planted effects; reports read by hand ([ADR 0062](../adr/0062-deep-analysis.md)).

| Run | Cost | Fallback reports | Planted effect found | Wrong lead |
|---|---|---|---|---|
| 1 | $0.032 | 2/5 (checker gaps) | 1/5 (November: GrabFood) | 2 (October led by GrabFood from an unanswered part; partial November vs all October) |
| 2, after fixes | $0.026 | 1/5 (`4 555 500.0`, fixed after) | 2/5 (overview, November) | 0; 2 shallow (one month instead of a trend; no branch split) |

The 3 failed reports of both runs pass the current checker when replayed from the cassettes ($0).
In the app (3 runs, $0.019), one summary claimed a rise on a quarter the data does not hold: a
claim with no number, which the checker cannot see.

## InfiAgent-DABench, a second benchmark (2026-12-23)

Every score above comes from one domain: Vietnamese shop sales. To see how the unchanged agent
does on data it was never built for, it ran once on the 257 validation questions of
[InfiAgent-DABench](https://github.com/InfiAgent/InfiAgent) (ICML 2024). The benchmark has 52
English CSV files from public GitHub repositories, covering finance, health, demographics, energy,
transport, science, and more. Code is in `eval/dabench/`
([ADR 0063](../adr/0063-dabench-second-benchmark.md)). The data is CC BY-NC 4.0, so it is
downloaded, not committed: no rows, questions, or answers are in the repository.

**Settings.**

| Setting | Value |
|---|---|
| Source | InfiAgent commit `3d6c4a7`; question and label files pinned by sha256 |
| Agent | LangGraph graph, `--analysis` on (the API default). The DataMate headline runs had it off. |
| Model | Groq `openai/gpt-oss-20b`, default per-question limits, one run |
| Manifest | `56ac14b1aed6`, code `8e36f56` plus the uncommitted eval package |
| Uploads | the generic pipeline (spec proposal, build, checks), with no benchmark-specific description |
| Reformat | version 1: one call per answered question turns the agent's answer into `@name[value]` lines. It sees no data and no label. |
| Scoring | `eval/dabench/score.py`, a reimplementation of the benchmark's rules: exact string match, or floats within 1e-6 |

**Split.** Before any result was seen, the questions were split by CSV file (seed 20261223) into
dev (26 files, 118 questions) and test (26 files, 139 questions). Later work tunes on dev only.
Test results leave the scorer only as aggregates, and test traces are never read.

**Headline: accuracy by question** (every sub-answer right, as the leaderboard uses). Every
question counts: a question with no answer, a stopped run, or an `unanswerable` is not correct.

| Set | Questions | Correct | Accuracy | 95% Wilson interval | Answered | Accuracy on answered |
|---|---|---|---|---|---|---|
| all | 257 | 100 | **38.9%** | 33.2–45.0% | 175 | 57.1% |
| dev | 118 | 49 | 41.5% | 33.0–50.6% | 75 | 65.3% |
| test | 139 | 51 | 36.7% | 29.1–45.0% | 100 | 51.0% |

Proportional by sub-question is 42.8%, and accuracy by sub-question 39.0% (all).

**Parity.** The benchmark's own `eval_closed_form.py` gives 57.14% on the same responses. That
equals our "accuracy on answered": the official script drops the 82 empty responses from its
denominator. The honest figure is 38.9%, and 57.1% is the figure computed the leaderboard's way.

**Next to the paper's leaderboard.**

| System | Accuracy by question |
|---|---|
| gpt-4-0613 | 78.99 |
| gpt-3.5-turbo-0613 | 60.70 |
| qwen-72b-chat | 59.92 |
| **DA-Agent after per-column reading, re-run with reformat v2 ([below](#numbers-and-dates-read-per-column-dabench-re-run-2026-12-26))** | **56.80** |
| daagent-7b (fine-tuned for this benchmark) | 51.36 |
| claude-2.1 | 47.47 |
| **DA-Agent, gpt-oss-20b, every question counts** | **38.91** |
| mistral-7b-instruct-v0.2 (best general 7B) | 38.67 |

The comparison is loose:
- **Tools.** The paper's agents run Python in a sandbox. DA-Agent has SQL on DuckDB and its fixed
  analyses, so it cannot run a normality test or train a model.
- **Model and date.** `gpt-oss-20b` (2025, a mixture of experts with about 3.6B active
  parameters) is not a 2023 model.
- **Reformat.** The paper's reformat step uses gpt-3.5-turbo-16k at temperature 0.2. Ours uses
  the agent's own model at temperature 0. The paper reports that dropping the reformat step costs
  gpt-4 about 6 points.
- **Data.** The paper's agents read each CSV directly. Here, every file first goes through
  ingestion, which types columns, parses dates, and drops duplicate rows.
- **Runs.** One run. Run-to-run noise on DataMate was about 3 points on 30 questions.

**By concept and level** (all 257; a question counts in each of its concepts):

| Concept | Questions | Accuracy |
|---|---|---|
| Correlation Analysis | 72 | 47% |
| Summary Statistics | 90 | 44% |
| Outlier Detection | 35 | 40% |
| Feature Engineering | 50 | 38% |
| Comprehensive Data Preprocessing | 45 | 31% |
| Distribution Analysis | 64 | 17% |
| Machine Learning | 19 | 0% |

By level: easy 52% (82 questions), medium 45% (87), hard 20% (88).

**Misses** (157 in all; 69 dev, 88 test):

| Kind | all | dev | test | Meaning |
|---|---|---|---|---|
| no answer | 74 | 38 | 36 | the agent abstained, said `unanswerable`, or stopped |
| value | 66 | 22 | 44 | a value differed from the label |
| format | 15 | 8 | 7 | an answer name was missing from the reformatted response |
| reformat | 2 | 1 | 1 | the raw value, rounded to the label's decimals, was right |

Stop reasons over all 257 questions: answered 216, unverified 17, invalid tool call 10, iteration
limit 7, no tool call 3, unreadable values 3, budget 1. No provider failures.

**Hidden columns.** Ingestion marked one column in one file as personal data. No question names
it.

**Cost and latency.**
- The agent cost $0.327 (1,578 calls, 4.2M tokens), and the reformat $0.011 (183 calls).
  That is $0.0013 per question.
- Preparing the 52 uploads cost $0.085, and a 10-question smoke run $0.019. The whole project
  cost $0.442.
- Latency per question: mean 12.9 s, median 10.5 s, p90 24 s, max 72 s.
- Wall time was 28 minutes with 2 workers.

**Dev audit by cause** (dev traces only). Of the 69 dev misses:
- **38 no answer.**
  - 17 `unanswerable`. About 9 need a test the agent lacks, such as Shapiro-Wilk,
    Kolmogorov-Smirnov, or a kernel density estimate. 3 hit a date column that ingestion left
    NULL.
  - 21 with no answer at all: unverified 9, invalid tool call 5, iteration limit 4, other 3.
- **22 value, 8 format, 1 reformat.**

The value misses led to two ingestion faults. Both affect any user who uploads such a file:
- **Numbers with three decimals read as thousands.** A value shaped like `12.345` was parsed
  with the Vietnamese thousands rule and became 12345, while `12.34` in the same column stayed
  12.34. The rule works value by value, not per column.
  - All 66 numeric columns that hold such values were misread, in 21 of 52 files (11 dev, 10
    test).
  - On dev, files with a misread column scored 17/56 (30%), with 16 value misses. The others
    scored 32/62 (52%), with 6 value misses. The files differ in other ways too, so this gap is
    not proof of cause. It is the first fix to try.
- **Date formats left unparsed.** 11 of 52 files have a date or datetime column with values
  left NULL. Examples of the formats: `Mar 05, 2016`, `09-May-2003`, `7-Sep-18`, ISO 8601 with
  `Z`, unix seconds, `1998-06`.
- **Exact duplicate rows dropped.** Ingestion dropped duplicate rows in 2 files. This moved a
  mean in the second decimal, compared with statistics over the raw file.

**Harness defect.** Reformat version 1 capped its output at 256 tokens, which is too little for a
reasoning model. 8 answered questions got an empty response. Version 1 stays frozen for these
numbers. A later version is scored on dev, or its test number is labelled a re-run.

## Numbers and dates read per column, DABench re-run (2026-12-26)

The first DABench run found two ingestion faults (above). Both are fixed by inferring the reading
of each column from all of its values
([ADR 0064](../adr/0064-column-locale.md), [design](../design/2026-12-25-column-locale.md)):
- **Numbers.** A column proves its decimal mark with values that can be read one way only:
  `18.27`, `1,234,567`, or `0.125` prove `.`, and `2,5` or `1.350.000` prove `,`. A column with
  no evidence borrows the mark the other columns of the dataset agree on.
- **The old Vietnamese rule stays for** a conflict, a value shaped like a local price (`22.000`
  or `49.900`, a group of three ending in zero), and a value with a local suffix (`49.900đ`,
  `25k`).
- **Dates.** English month names, ISO with `Z` or an offset, and year-month are always accepted.
  The day and month order comes from values over 12. A date column whose values are all unix
  seconds is read as such.

The spec, the profile, and every prompt are unchanged, so the stored specs rebuild at $0.

**$0 rebuilds from the saved specs, old code against new code** (`eval/ingestion/compare_builds.py`):

| Data | Columns | Values changed | Number columns misread (x.yyy) | Files with an unparsed date column |
|---|---|---|---|---|
| DataMate dev shops (24) | 1,180 | **0** | — | — |
| DABench dev files (26) | 252 | 41,450 | 38 -> 10 | 8 -> 2 |
| DABench test files (26) | 274 | 17,942 | 28 -> 0 | 2 -> 0 |

- **What is still misread (dev).**
  - 9 columns of one file write fixed three-decimal floats, such as `27.450` and `2.000`. These
    look like local prices, so the old rule stays.
  - One more column is read right but typed `money` by the spec, which rounds to whole numbers.
- **Dates still unparsed.** Two date columns use forms outside the design: a trailing `_TAI`
  and an `A.D.` prefix.
- **Vietnamese shops.** 52 Vietnamese number columns now read with `.` as the decimal mark, for
  example exports written like `12,500.0000`, and no value changed.
- **Dev only.** The rule that a leading-zero group such as `0.125` proves a decimal mark was
  found on dev.
- **Fixes from the final review.**
  - Without the fixes, `49.900đ` and `49.900` next to a decimal column would have read as 49.9.
  - Cell-by-cell parsing made date columns 10–60x slower.
  - Quantities such as `2.5 kg` gave no evidence.
- **After the fixes.** The table above is for the final code. The Vietnamese rebuild is still 0
  changed, and the test files' build is unchanged. On dev, 4 columns of the fixed-decimal file
  went back to the old reading.

**Reformat version 2.** The output cap was raised from 256 to 2048 tokens. Rescoring run 1's
answers with v2 separates its effect from the ingestion fix.

**Agent runs.** Same settings as run 1 (graph, `--analysis`, Groq `gpt-oss-20b`, 2 workers), on
the rebuilt datasets, with the same agent prompt (`f2dd6f1c64e07294`) and manifest
`b486a4d22c8c`. Dev ran first, and test ran once after it. The test number is a re-run, because
the reformat version changed. Test results are aggregates only.

The runs used the build from before the review fixes:
- **Test:** the test files' data is identical under the final code, so the test result stands.
- **Dev:** 3 dev questions name the 4 columns that changed back, and 2 of them were right in
  run 2. Under the final code, dev would likely be 67 rather than 69.

| Set | Run 1, reformat v1 | Run 1, reformat v2 | **Run 2: per-column reading, reformat v2** | 95% Wilson interval (run 2) |
|---|---|---|---|---|
| dev (118) | 49 (41.5%) | 53 (44.9%) | **69 (58.5%)** | 49.5–67.0% |
| test (139) | 51 (36.7%) | 54 (38.8%) | **77 (55.4%)** | 47.1–63.4% |
| all (257) | 100 (38.9%) | 107 (41.6%) | **146 (56.8%)** | 50.7–62.7% |

- **Where the gain comes from.**
  - The reformat accounts for +7 of the +46 questions.
  - The ingestion fix accounts for +39: +16 on dev and +23 on test.
  - On dev, files the fix touched (80 questions) went +20 / −4. The other files (38 questions)
    did not change on a single question.
  - The 4 dev losses come from a date order that is now used where the label follows file
    order (1), an invalid tool call (1), and last-decimal differences (2). None is a misread.
- **Accuracy on answered** (the official script's figure) is 76.4% (146/191).
- **Misses on test.** No answer 34, value 24, format 3, reformat 1. Run 1 had value 44 and no
  answer 36.
- **By concept on test.**
  - Correlation rose from 17 to 28 of 42, Summary Statistics from 21 to 31 of 51, and Feature
    Engineering from 12 to 18 of 34.
  - Distribution rose from 7 to 12 of 36. Machine Learning stays at 0 of 8.
- **The paper's leaderboard.** 56.8% now sits between gemini-pro (56.42, not in the table above)
  and gpt-3.5-turbo-0613 (60.70). Test alone (55.4%) is the cleaner comparison, since rules were
  tuned on dev. The protocol differences above still apply.
- **One run per set.** On dev, the flip pattern (gains only on touched files, no change
  elsewhere) is stronger evidence than the size of the gain.
- **Cost.**
  - Agent: $0.134 on dev and $0.173 on test.
  - Reformat v2: $0.023 over four passes.
  - Total: $0.330.
  - Latency per question fell from 12.9 s to 8.3–8.5 s on average, because fewer questions
    fight NULL columns.

## Statistical tests in `analyze` (2026-12-26)

[ADR 0065](../adr/0065-statistical-tests.md). `eval/analysis/questions.jsonl` on the synthetic shop:
14 analysis questions (4 new, for `compare_groups` and `distribution`) and 7 controls that need no
analysis. Graph agent with `--analysis`, Groq `gpt-oss-20b`, 3 attempts. The bar, set before run 1:
right kind on 11 of 14 and correct on 10 of 14.

| Run | Questions | Right kind | Correct | Cost |
|---|---|---|---|---|
| 1 | 14 analysis | 13, 12, 11 of 14 | 11, 9, 9 of 14 | $0.048 with the controls |
| 1 | 7 controls | no analysis called in the 12 that ran | 12 of 12 | |
| 2, after the fix | 4 new | 12 of 12 | 11 of 12 | $0.019 with the controls |
| 2, after the fix | 7 controls | no analysis called in 21 | 20 of 21 | |

- **Run 1 missed the bar** on correct answers. All 12 calls for the new questions used the right
  kind, but the model sent `welch` for a question naming a one-way ANOVA in 2 of 3 attempts. The
  prompt now maps test names to values. The 200,000-token cap skipped 9 control attempts.
- **Run 2 covered only the 4 new questions and the controls**, so the bar on all 14 is not retested.
  The named ANOVA ran as asked in 3 of 3.
- **Two misses in run 2, neither in the test itself:** SQL that took Friday and Saturday as the
  weekend (DuckDB counts Sunday as 0), and a control answered with the revenue, not the channel.
- **The 10 older analysis questions** in run 1: right kind 24 of 30 (24 before), correct 20 of 30
  (21 before). That is within noise. Forecast and outlier questions still miss.
- The grader accepted a wrong weekend split at first. It now also checks the difference, and the
  run 1 numbers above use the stricter check.

### DABench dev with the statistical tests

Same settings as the previous dev run (graph, `--analysis`, 2 workers, reformat v2). 118 questions,
$0.144 with the reformat. The bar, set before the run: 8 of the 13 dev questions that need a test the
agent did not have.

| | Previous run | This run |
|---|---|---|
| The 13 reachable questions | 0 | **7** (bar 8: not passed) |
| All dev questions | 69 (58.5%) | 73 (61.9%) |

- **The bar was missed by one, so the test split was not run.**
- **The total is within noise:** 10 questions gained, 6 lost (sign test p = 0.45). The previous run
  scores about 67 under the final code of ADR 0064.
- **None of the 20 questions that used a new kind went from right to wrong.** One lost question asks
  for a two-sample Kolmogorov-Smirnov test, which `compare_groups` does not offer: the plan chose
  that kind, then the model tried to write the test in SQL and abstained.
- **In 5 of the 6 reachable misses the test result was right**, and the answer was lost afterwards:
  3 gave the p-value and dropped the conclusion, 1 had a four-part answer refused 7 times for its
  format until the iteration limit, and 1 was right but written `false` where the script wants
  `False`. In the sixth the model sent `student` for an unnamed "two-sample t-test", where the label
  is Welch's.
- **Next lever: answers with several parts.** `answer_format` is the most common tool error (75).
