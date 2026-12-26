# Architecture

DA-Agent turns uploaded tabular files and a free-form description into a queryable dataset, then
answers questions about it with cited, verified results.

This document describes the design as built; the few parts that are not built say so. See
[progress.md](progress.md) for the current state. Security controls are in
[threat-model.md](threat-model.md), and the reasons behind major choices are in [adr/](adr/).

## System overview

```
React ──HTTP/SSE──> FastAPI ──> Postgres (jobs, state, checkpoints, audit, costs)
                                   │ job
                                   v
                         Worker (ingestion + LangGraph) ──> LLMClient ──> Groq/Gemini/Claude/vLLM
                                   │ code and SQL execution requests only
                                   v
                         Runner ──> Sandbox container (no network, no secrets)
                                   └─ Sees only its own dataset, read-only

Across all services: OpenTelemetry → Phoenix
```

**Stack:** Python 3.12, uv, Ruff, pyright, pytest, FastAPI, Pydantic, LangGraph with the Postgres
checkpointer, DuckDB, sqlglot, Vega-Lite, React + Vite + TypeScript.

## Components

| Component | Responsible for | Must never |
|---|---|---|
| Web (React) | Upload, spec approval, chat, chart and trace views | Hold provider keys, or render model output as trusted HTML |
| API (FastAPI) | Auth, workspace scoping, enqueueing jobs, SSE, rate limits | Run generated code or call LLMs in request handlers |
| Worker | Claiming jobs, ingestion pipeline, running the graph | Run generated code, or hold the Docker socket |
| LLMClient | Provider calls, retries, fallback, circuit breakers, outbound limits, caching, cost records | Be bypassed: nodes never call provider SDKs directly |
| Runner | Starting sandboxes, enforcing limits, returning bounded results | Accept anything other than a run request for a known dataset |
| Sandbox | Running one SQL query or Python snippet | Have network access, secrets, other datasets, or eval answers |
| Postgres | Jobs, checkpoints, datasets, audit log, cost ledger | Store large results: those are artifacts on the volume |
| Phoenix | Traces and spans | Receive unmasked sensitive columns |

## Module map

| Path | Contents |
|---|---|
| `src/da_agent/api/` | FastAPI routes, auth, SSE |
| `src/da_agent/worker/` | Job claiming and execution |
| `src/da_agent/runner/` | Runner service and sandbox lifecycle |
| `src/da_agent/agent/` | Graph, nodes, state, tools, verification |
| `src/da_agent/ingestion/` | Readers, table detection, profiling, `DatasetSpec`, loader |
| `src/da_agent/llm/` | `LLMClient`, provider adapters, price table, breaker, rate limiters, replay |
| `src/da_agent/reports/` | Standalone HTML reports of a run; plain explanations of its SQL |
| `src/da_agent/storage/` | Postgres access and the artifact store |
| `src/da_agent/security/` | SQL guard and masking |
| `src/da_agent/telemetry/` | OpenTelemetry setup |
| `web/` | React + Vite app |
| `sandbox/` | Sandbox image |
| `deploy/` | Compose files and deployment config |
| `examples/` | Generated demo data |
| `eval/scorer/` | Scorer, the only code allowed to read `answers.jsonl` |
| `eval/datamate/` | Adapter from `AgentAnswer` to the competition format |
| `eval/splits/` | Shop splits and question sets |
| `eval/reports/` | Raw run output, gitignored because it can contain answers and cell values |
| `docs/eval/` | Published aggregate results |
| `tests/` | `unit/`, `integration/` (Docker or Postgres), `security/` (boundary attacks) |

Dependencies point inward: `api`, `worker`, and `runner` may use `agent`, `ingestion`, `llm`,
`storage`, and `security`. Nothing under `src/` imports from `eval/`.

## Deployment

`docker compose up` ([compose.yml](../compose.yml), [ADR 0024](adr/0024-runner-service.md)):

```
browser ─127.0.0.1:8080─> web (nginx: UI files, /v1 proxy)
                            │ edge network
                            v
                           api ── worker ──> model providers (internet, edge network only)
                            │       │ HTTP + token
            backend network │       v
            (no route out)  │     runner ──docker.sock──> sandbox containers (--network none)
                            v
                         postgres            phoenix (127.0.0.1:6006)
```

- `api`, `worker`, and `runner` share the named volume `da-agent-data` at `/data`. Sandboxes mount
  subpaths of the same volume, so the runner never passes host paths to Docker.
- API, worker, and sandboxes run as user 10001; the runner runs as root, as the socket's holder.
- `python -m da_agent.worker` without `DA_AGENT_RUNNER_URL` starts sandboxes itself. That is for
  local development only.

## Sign-in and operations

- **Who calls the API** ([ADR 0025](adr/0025-browser-sessions-and-login-links.md)): scripts send an
  API key as a bearer token. Browsers open a one-time login link (`/login#token=...`, printed by
  `python -m da_agent.admin login-link` or made in the UI) and get an `HttpOnly` session cookie.
  A session is a workspace member or the operator. The operator has no workspace.
- **Operator dashboard** ([ADR 0026](adr/0026-operator-dashboard.md)): the same UI shows the
  operator `/v1/ops/summary` and `/v1/ops/failures`, aggregates over `jobs`, `llm_calls`,
  `run_events`, `audit_log`, and `datasets`: queue health, run outcomes, latency, model calls and
  failed attempts, cost against budgets, quality signals, sign-ins, and recent failures. Phoenix
  stays the place for a single run's detail.
- **Agent versions** ([ADR 0038](adr/0038-run-manifest.md)): each worker builds a manifest when
  it starts (git sha, a fingerprint of the prompts and tool specs, model routes, limits) and
  registers it in `agent_versions`. Every claim of a job writes a `job_attempts` row with the
  worker, the version, and the trace id, and spans carry `gen_ai.agent.version`. Run checkpoints
  carry the version in their metadata, so a run continued by another version is marked
  `resumed_from_version`. Eval runs write a manifest of the same form into `metrics.json`.
- **Record and replay** ([ADR 0039](adr/0039-record-replay.md)): `da_agent.llm.replay` wraps
  adapters. An eval run with `--record` writes each model outcome to a JSONL cassette keyed by a
  hash of the request; `--replay` answers from it at $0, so changes after the model are measured
  without model noise. A request not in the cassette stops the question and names the first message
  that differs. Only eval wires it; cassettes stay in gitignored reports.
- **Model call resilience** ([ADR 0041](adr/0041-llm-resilience.md)): each process keeps a
  circuit breaker per route, so a failing provider is skipped for a cooldown instead of retried
  by every request. Outbound requests and tokens per minute per route are limited before a call,
  in memory or, for worker replicas sharing a key, in Postgres `rate_buckets` (fail open).
- **Stopping runs** ([ADR 0042](adr/0042-cancel-deadline-time-travel.md)): each run has a stop
  token checked before model calls, between nodes, and during client waits. A user cancel (job
  status `cancelled`), the run deadline (`deadline_exceeded`, 300 s), or a lost lease ends the run
  and keeps its checkpoints. Operators read and fork those checkpoints with
  `python -m da_agent.timetravel`.
- **Feedback and golden cases** ([ADR 0043](adr/0043-feedback-goldens.md)): members rate finished
  answers 👍 or 👎, with fixed reasons and an optional note on 👎. A 👍 on an answer makes a golden
  case, which operators rerun against current code with `python -m da_agent.goldens`, in-process
  and outside the job queue. The ops summary shows feedback counts, reasons, and the 👍 rate per
  agent version; notes never leave the workspace's own views.
- **SLOs and alerts** ([ADR 0044](adr/0044-slo-alerts.md)): the worker and the API count run
  outcomes, latency, queue wait, model calls, and requests with `prometheus_client` and serve them
  on port 9100 inside the Compose networks; the API adds queue, budget, and feedback state read
  from Postgres. Prometheus records four SLIs with 7-day objectives and fires multiwindow
  burn-rate and health alerts; Alertmanager groups and inhibits them and posts to a webhook. The
  ops dashboard lists firing alerts.

## Request flow

1. The client uploads files. The API stores them and enqueues an ingestion job.
2. The Worker runs ingestion and produces a proposed `DatasetSpec` with a validation report.
3. The user approves or edits the spec, and the Worker loads the data into DuckDB.
4. The client asks a question. The API enqueues a run and streams progress over SSE.
5. The Worker runs the graph, sending SQL and Python to the Runner.
6. The result is a structured `AgentAnswer` with citations to tool results and artifacts.
7. Reading a run, the API explains the answer's queries in plain words, read from the SQL with
   sqlglot; no model call ([ADR 0035](adr/0035-plain-explanation-from-sql.md)).
8. To add files to a `ready` dataset, the client posts them to `/v1/datasets/{id}/files`. The API
   stores them in a new folder and opens a dataset **version**; a `version` job checks it while
   chat keeps using the current version ([ADR 0045](adr/0045-dataset-versions.md)).

## Ingestion

Steps 1–6 run inside a sandbox container, so untrusted bytes never reach a process that holds
secrets ([ADR 0009](adr/0009-parse-uploads-in-sandbox.md)).

1. **Safety checks:** limits on size, file type, and row count. Reject zip bombs. Ignore macros and
   junk files such as `Zone.Identifier`.
2. **Raw read:** xlsx, csv (with encoding detection), and SQLite become raw text tables.
3. **Table detection:** find header rows, drop title rows, split by sheet. Code also reads each
   sheet's grid: regions, row roles, and families of sheets that share a layout. A family whose
   layout is not "one header row, then records" is flagged; the ingest model proposes a
   `LayoutSpec` of fixed operators for flagged families only (header layers, context from titles
   and sheet names, sections, unpivot, column groups, paired rows, `key: value` lines, packed
   cells). Code applies each candidate in a fresh ingest, scores coverage of every filled cell and
   the output's shape, and keeps the best; without a winner the fast path stays. Layout tables
   carry `_cell`, the sheet range of each record, and the chosen layout is stored in the approved
   spec ([ADR 0052](adr/0052-layout-layer.md)).
4. **Profile:** per-column statistics and value patterns, plus rare row shapes (sets of filled
   columns) with example rows, which point at subtotal and note rows. A frequent sparse shape is
   reported too when it looks like subtotals ([ADR 0054](adr/0054-frequent-subtotal-shapes.md)),
   and columns blank together and written once per group are listed as fill-down hints
   ([ADR 0055](adr/0055-fill-down-hints-and-dash-cells.md)).
5. **LLM proposes a `DatasetSpec`** from the profile and the user's description: column types and
   roles, parsing, fill-down and dedupe rules, rules that exclude non-record rows, relationships,
   glossary, business rules, data time range, sensitive columns.
6. **Code validates the spec:** dry-run it and report parse rates. Unparseable values go to a
   `_quarantine` table and excluded rows to an `_excluded` table, so nothing is silently dropped.
   Parse rates under 98%, and exclude rules that look like they remove records, go back to the LLM,
   up to 3 attempts. These values held on all 24 dev shops ([ADR 0010](adr/0010-exclude-non-record-rows.md)).
   Code removes exact repeats when a key of one or two columns proves them double entries, keeps
   source column names that are already identifiers, and lists the values of text columns with
   few of them for the agent ([ADR 0012](adr/0012-schema-names-values-and-double-entries.md)).
   In text columns, code merges spellings of one value (case, spaces, tone placement, a name
   typed without accents) before dedupe; near spellings stay apart
   ([ADR 0056](adr/0056-spelling-merges.md)).
   After a good build, one model call labels the values of transaction status columns with
   fixed groups, checked by code; a rebuild adds `<column>_group`
   ([ADR 0057](adr/0057-status-groups.md)).
7. **The user approves the spec** in the UI. Evals auto-approve.
8. **Load into DuckDB:** the agent queries only cleaned views. Original columns stay available for
   cross-checking.

`DatasetSpec` is declarative data interpreted by our code. It never contains executable code. There
is no fixed canonical schema and no DataMate-specific code ([ADR 0006](adr/0006-dataset-spec.md)).

Implemented in `src/da_agent/ingestion/`:
- `raw.py` (steps 1–4, sandbox job `ingest`), `grid.py`, `layout_findings.py`, `layout_spec.py`,
  and `layout_apply.py` (step 3's layouts, in the sandbox), `propose_layout.py` (layout
  proposals, Worker), `propose.py` (step 5, Worker), `build.py` (steps 6
  and 8, sandbox job `build`), and `pipeline.py`, which repairs a spec up to 3 times.
- Code, not the model, settles what code can tell: groups of three digits always mean thousands,
  and a column cannot be both day-first and month-first.
- Columns the raw profile marks sensitive are always hidden. Only the user hides more, on
  approval: a model proposal's `sensitive` is replaced by the profile's (ADR 0053).
- Invalid parts of a proposal are dropped one column at a time and sent back for repair.
- A parse rate shows how many values parsed, not whether they parsed correctly. A wrong number
  format once read `22,000` as 22 at a 99% parse rate.
- The build also profiles each visible column (distinct values, number range and mean, frequent
  values) for the data overview people see; the agent's prompt does not use it
  ([ADR 0034](adr/0034-column-profile-at-build.md)).

### Dataset versions

Adding files makes a new row in `dataset_versions`; `datasets.current_version` is what runs read,
and each run records the version it started on. The `version` job (Worker, ingestion in the
sandbox) matches each raw table to the current version by header: unchanged, grown, or new. It
builds with the existing spec and decides in code ([ADR 0045](adr/0045-dataset-versions.md)):

- same shape, no overlap, new rows pass the quality checks: apply, no model call;
- overlap by key, exact row, or date range: wait for a choice per table (replace, drop the
  overlapping new rows, keep both);
- a new table or failing quality: the model proposes spec entries for new tables only and
  before/after repairs for failing columns; the user approves. Existing table specs are never
  changed by the model.

Only `apply` changes `current_version`, in one transaction. Version folders are siblings: the
build is `<dataset id>-v<n>`, the upload `<dataset id>-v<n>-<8 hex>`. Turns answered on an older
version are labelled in the prompt and the UI.

## Agent graph

```
plan ─┬─ ambiguous and interactive ─> clarify (interrupt, at most once) ─> plan
      └─> agent ⇄ tools ─(submit_answer)─> verify ─┬─ pass ────────────────> answer
            ^                                     ├─ fail, repairs left (2) ┘
            └─────────────────────────────────────└─ fail, none left ───────> abstain
```

| Node | Job |
|---|---|
| `plan` | One model call: steps, ambiguity, and a question for the user, from the question, documents, and schema |
| `clarify` | Interrupt and wait for the user, in interactive runs only |
| `agent` | One model turn of the bounded tool loop |
| `tools` | Run that turn's tool calls; all read-only |
| `verify` | Run code checks and route the result |
| `answer` | Return the verified `AgentAnswer` |
| `abstain` | Stop with a reason: limits, budget, or an answer that failed verification |

Rules ([ADR 0013](adr/0013-agent-graph.md)):

- Every loop has hard limits: tool iterations, repair attempts, tokens, and money.
- Routing is code. The LLM supplies judgment, not control flow that code can decide.
- Each model turn is a checkpoint. A resume repeats at most the running turn, and tools only read.
- A provider failure leaves the run open at its last checkpoint, so a retry continues it.
- Eval runs never interrupt: the plan follows the documents' defaults for ambiguous questions.

### State

Now: `question, as_of, clarifications, plan_steps, messages, steps, iterations, nudges, repairs,
proposed, verified, verify_problems, answer, stop_reason, error`. The dataset, model client, and
tracer are runtime context, not state; the worker keeps workspace and dataset ids in Postgres.

State stays small and serializable. Large results are stored as artifacts, and state keeps only a
preview and a reference. Each field has one owner node, and accumulating fields have explicit
reducers.

### Tools

`describe_dataset`, `search_rules`, `run_sql`, `make_chart` (only when a run asks for charts),
`analyze` (only when a run asks for analysis), `submit_answer`. Questions to the user go through
the `clarify` node, not a tool. Not built: `profile_column` and `run_python`; free-form Python was
tried and misused by the target model ([ADR 0051](adr/0051-fixed-analyses.md)).

When a `run_sql` result looks empty and a text filter names a value its column does not hold,
the result carries a `note` with the closest values of that column or of another text column
of the table; code never rewrites the SQL ([ADR 0058](adr/0058-value-hints.md)).

`analyze` runs a fixed analysis on one query's result:
- **Kinds:** `explain_change`, `trend`, `forecast`, `correlation`, `outliers`, `balance`
  ([ADR 0060](adr/0060-balance-analysis.md)), `compare_groups`, and `distribution`
  ([ADR 0065](adr/0065-statistical-tests.md)).
- **Code, not the model, does the rest.** It reads every row, picks the method, and refuses what
  would mislead: an average to split, or a range past the data.
- **Where it runs:** in the sandbox (`StatsRun`, `POST /v1/stats` on the Runner).
- **How it is chosen:** the plan names the kind in a required field when analysis is offered, and
  a run can force a kind.

Tools have Pydantic input and output schemas and bounded output. Errors come back as structured
results the model can act on, and do not crash the graph.

### Verification

Mostly code, not LLM self-assessment ([ADR 0007](adr/0007-code-first-verification.md)). Done:

- An answer needs a successful query, and every number in it must match a query result within
  rounding.
- Arithmetic on typed numbers, such as `SELECT 11.0 / 913 * 100`, is allowed only when those
  numbers came back from queries that read the data. Scale constants (0, 1, 100) and ROUND's
  digits are exempt.
- The queries behind the answer filter dates to a period the data covers. Periods are read from
  the SQL with sqlglot, and the build records each date column's range, which `describe_dataset`
  also shows. A period entirely outside the data means no rows, not 0.
- Joins do not repeat the rows an answer aggregates. For each SELECT that sums, averages, or
  counts across a join, one read-only probe with the same FROM, JOIN, and WHERE compares how
  often each table's rows appear with how many there are (`count(rowid)` against
  `count(DISTINCT rowid)`). An aggregate fails only when every table it reads repeats, so a
  lookup price repeated per line passes. A probe that errors is skipped.
- No row the queries read has a value the build could not parse. Clean rows keep `_source` and
  `_row`, and `_quarantine` lists failed values by the same keys, so a probe counts them inside
  the query's rows. A hit withholds the answer without a repair ([ADR 0014](adr/0014-probe-checks-in-verify.md)).

- A fixed analysis is a query record too ([ADR 0051](adr/0051-fixed-analyses.md)). Its table
  and summary are query results for tracing, and its SQL goes through the period, fan-out, and
  unreadable-value checks like any evidence query.

Not built: recomputing important answers a second way, which was planned for the reliability
phase and cut for time.

### Memory and RAG

- **Short-term:** thread state in checkpoints.
- **Conversation:** the last three finished turns of a conversation, read from saved results into
  a document; each run keeps its own thread ([ADR 0030](adr/0030-conversation-and-dataset-memory.md)).
- **Long-term, per dataset:** the approved spec and rules, plus `dataset_memories`: corrections,
  aliases, and verified examples that people write or approve. A run reads the approved ids the
  API recorded in its payload, as a document after the dataset's own; past ten, on demand through
  `search_rules`. The graph never writes memory, and eval runs use none.
- **Metric definitions:** a `metric` entry names a measure and its row filters, saved from an
  answer's SQL by the server and read first among the notes; stale ones are skipped, and code marks
  answers that used one ([ADR 0036](adr/0036-metric-definitions.md)).
- **RAG:** dataset docs and rules. Rules that shape every answer stay in the prompt. Topic sections
  are listed by title and fetched with `search_rules`, by title or keywords
  ([ADR 0008](adr/0008-rules-on-demand.md)). Embedding retrieval was cut: about ten
  sections fit in the prompt, and the failures it would address came from elsewhere (note 05).

### Output

`AgentAnswer` holds a kind, a value, and an optional reason. `AgentResult` adds the steps taken, and
its successful queries are the evidence behind the answer. The `eval/datamate` adapter converts it to the competition format, and
the core does not know that format. Charts are Vega-Lite specs that code builds from a query: the model names a mark and result
columns, never writes the spec, and gets back no rows ([ADR 0015](adr/0015-charts-built-by-code.md)).
`make_chart` is offered only when a run asks for charts, and `AgentResult.charts` returns the specs.
A fixed analysis is a `QueryRecord` whose `analysis` field holds its kind, arguments, summary,
notes, and a chart code built from its table. `AgentResult.analyses` lists them, and the web shows
each evidence analysis as a card ([ADR 0051](adr/0051-fixed-analyses.md)).
Reports are standalone HTML, and every number links to the query cell that produced it
([ADR 0016](adr/0016-html-reports.md)). `AgentResult.queries` holds the rows the model saw.
A query's whole result downloads as CSV through an `export` job: the worker re-runs the stored SQL
in a sandbox that writes the file, and the API serves it to the workspace for 24 hours. Charts
download as PNG or SVG from the browser ([ADR 0032](adr/0032-result-export.md)).
A person who knows SQL can edit a query in the SQL tab and run it as a `query` job: the API
checks it with the SQL guard before queuing, and the worker runs it in a sandbox like agent SQL
([ADR 0033](adr/0033-edited-sql-as-a-query-job.md)).

## Failure handling

| Failure | Expected behaviour |
|---|---|
| Worker killed mid-run | Another worker resumes from the last checkpoint and does not repeat finished steps |
| LLM 429 or timeout | Retry with backoff, then fall back to another provider, then fail the run cleanly |
| Tool or sandbox crash | Structured tool error returned to the model, within the iteration limit. The model sees the error type only; the trace keeps the exception |
| Sandbox cannot start (Docker down) | The Runner returns an error result instead of raising; verification probes that crash are skipped |
| Budget exceeded | Stop cleanly with partial work and a clear status |
| Verification keeps failing | Abstain after 2 repair attempts instead of returning an unverified answer |
| Answer reads values the build could not parse | Withhold it, naming the column and the row count |
| Malformed upload | Reject or quarantine with a report that the user can read |

## Open questions

| Question | Decide by |
|---|---|
| Add a sandboxed code-transform step beside the declarative spec, for layouts the spec cannot express (pivots, several tables in one sheet)? Its output must pass the same row accounting and parse-rate checks. Kept out for now ([ADR 0006](adr/0006-dataset-spec.md)) | When a dataset needs it |
