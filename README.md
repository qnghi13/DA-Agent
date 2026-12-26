# DA-Agent

[![CI](https://github.com/qnghi13/DA-Agent/actions/workflows/ci.yml/badge.svg)](https://github.com/qnghi13/DA-Agent/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/tag/qnghi13/DA-Agent?label=release)](https://github.com/qnghi13/DA-Agent/pkgs/container/da-agent)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)

An open-source agent that analyses uploaded CSV, Excel, and SQLite files. You upload data with a
free-form description and ask questions. It answers with results you can trace back to the queries
that produced them. The UI is in English and Vietnamese.

**Stack:** Python 3.12, LangGraph with a Postgres checkpointer, FastAPI, Pydantic, DuckDB, sqlglot,
Vega-Lite, React with Vite and TypeScript, OpenTelemetry with Phoenix, Prometheus, Docker Compose.

> **Status:** a learning and portfolio project. The agent, ingestion, sandbox, HTTP API, web UI,
> operator dashboard, and Docker Compose packaging work and are tested. It has not run in
> production.

https://github.com/user-attachments/assets/778b628c-d963-4e9e-9d9c-96c050f006b6

*A 2½-minute narrated walkthrough: upload a café's sales export, review the proposed spec, ask
questions in English and Vietnamese, and see the SQL behind each answer.*

![Asking a question: the answer, its chart, and the SQL behind it](docs/images/chat.png)

<table>
  <tr>
    <td><img src="docs/images/review-spec.png" alt="Reviewing the proposed spec for an upload" /></td>
    <td><img src="docs/images/operations.png" alt="The operator dashboard in dark mode" /></td>
  </tr>
  <tr>
    <td>Review how uploaded files will be read before any question</td>
    <td>The operator dashboard: queue, outcomes, latency, model errors, cost</td>
  </tr>
</table>

## Highlights

- **Measured on unseen data.** Scores are +1 per correct answer, −1 per wrong one, and 0 per
  abstention, so the agent abstains rather than guess. On 150 questions from 6 shops held out from
  development and run once (v0.1.0), 60% correct and 9% abstained, at about $0.002 and 6 seconds
  (median) per question with `gpt-oss-20b` ([Evaluation](#evaluation)).
- **Tested outside its home domain.** The agent was built on Vietnamese shop data, then run
  unchanged on InfiAgent-DABench: English CSV files from finance, health, energy, and more. The
  first run exposed faults in how files were read. After fixing them on the dev split, accuracy on
  the test split rose from 37% to 55%
  ([InfiAgent-DABench](#infiagent-dabench-other-domains)).
- **Generated code never runs on the host.** File parsing and every SQL query run in containers
  without network or secrets, behind a read-only SQL guard. Escape attempts are tests.
- **Answers are checked by code, not by another model.** Numbers must come from query results,
  periods must fall inside the data, and joins must not double-count. A failed check gets two
  repairs, then the agent abstains.
- **Crash-safe and budgeted.** Every model turn is a Postgres checkpoint, so a killed worker's
  run resumes without repeating steps. Token and money limits per run and workspace, a circuit
  breaker for model providers, cancel, and deadlines.
- **Operable.** OpenTelemetry traces, a cost ledger per model call, an audit log, an operator
  dashboard, and Prometheus SLO alerts.
- **Decisions on record.** 65 [architecture decision records](docs/adr/README.md), a
  [threat model](docs/threat-model.md), and about 2,700 Python and 200 web tests in CI.

What measuring taught: clean data mattered as much as the agent. On one shop with many double
entries, removing the ones code can prove took correct answers from 3 to 16 of 30. On DABench, the
largest gain came from reading numbers and dates correctly, with the agent's prompt unchanged. The
LangGraph workflow scored the same as a plain tool loop. A one-shot text-to-SQL prompt on the same
prepared data scores +42 against the agent's +67, at half the cost: the agent mostly answers more
questions, not better ones. The workflow stays for checkpoints and verification, not for score.

## Quick start

Requires Docker Engine 26 or later with the Compose plugin, and a [Groq](https://console.groq.com)
API key (free tier).

```bash
cp .env.example .env          # then fill in the three required values
docker compose up -d --build  # the first build takes a few minutes
docker compose exec api python -m da_agent.admin create-workspace "My shop"   # prints its id and a key
docker compose exec api python -m da_agent.admin login-link --workspace WORKSPACE_ID
```

Open the printed link within 15 minutes; it signs the browser in and works once. Upload the three
files in `examples/demo-shop/`, approve the proposed spec, then ask "What was the revenue in June
2026?" (8,714,000 VND). "Invite or add a device" in the UI makes more links for the workspace.

For the operator dashboard (queue, outcomes, latency, model errors, cost against budgets, recent
failures), run `login-link --operator` and open that link. Traces are in Phoenix at
http://127.0.0.1:6006. If the UI is not served from http://127.0.0.1:8080, set
`DA_AGENT_PUBLIC_URL` to its address: links point there, and the API refuses changes from other
origins.

Before you upload your own data, know what leaves the machine: column profiles, sample values,
and query results go to the model provider. Sandboxes are containers (runc) without network
access, which is not a hard boundary against kernel exploits. See the
[threat model](docs/threat-model.md).

To run a released version without building, set `DA_AGENT_IMAGE=ghcr.io/qnghi13/da-agent` and
`DA_AGENT_TAG` (for example `0.1.0`) in `.env`, then `docker compose pull` and
`docker compose up -d --no-build`. Releases are published from version tags
([ADR 0028](docs/adr/0028-release-images-to-ghcr.md)). `0.1.0` is older than much of what this page
describes, such as the fixed analyses, so build from source to get everything.

`deploy/smoke.sh` checks a running stack without calling a model. `docker compose down` stops it;
add `-v` to delete all data.

## How it works

```mermaid
flowchart LR
    browser["Browser<br/>React UI"] -- "HTTP, SSE" --> api["API<br/>FastAPI"]
    api --> pg[("Postgres<br/>jobs, checkpoints,<br/>audit log, costs")]
    worker["Worker<br/>ingestion, LangGraph agent"] -- "claims jobs" --> pg
    worker --> llm["LLMClient"] --> providers(("Model<br/>providers"))
    worker -- "one SQL query" --> runner["Runner"] --> sandbox["Sandbox<br/>DuckDB, no network,<br/>read-only dataset"]
```

The same system drawn as one bench, with numbers that follow a question through it:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/architecture-dark.svg" />
  <img src="docs/images/architecture-light.svg" alt="The system drawn as one bench: a terminal cabled to an intake box, a four-drawer card cabinet, a carriage on rails cabled to a teleprinter with an antenna, and an airlock that passes one lit SQL card into a sealed glass box holding a clamped data cartridge." />
</picture>

1. **Browser** (the terminal): the React UI, talking to the API over HTTP and SSE (two cables).
2. **API** (the intake box): FastAPI. It checks sign-in, scopes each request to a workspace, and
   queues a job; it never runs generated code or calls a model.
3. **Postgres** (the card cabinet): four drawers for jobs, checkpoints, the audit log, and costs.
4. **Worker** (the carriage on rails): claims a job card from the open drawer and runs ingestion
   and the LangGraph agent.
5. **LLMClient** (the teleprinter with an antenna): the only part that reaches model providers.
6. **Runner** (the airlock): starts sandboxes. The lit card in its slot is a SQL query, the only
   thing that goes in.
7. **Sandbox** (the glass box): no cables, so no network and no secrets, and one dataset clamped
   down read-only.

Results come back the same way: runner to worker, worker to Postgres, and the API streams progress
and the answer to the browser.

- **Messy files become a reviewable spec.** Code profiles each upload inside a sandbox. The model
  proposes a declarative `DatasetSpec` (types, number and date formats, rows to exclude,
  sensitive columns), code dry-runs it and reports parse rates, and the user approves it before
  anything is queried ([ADR 0006](docs/adr/0006-dataset-spec.md)).

```mermaid
flowchart LR
    upload --> profile["profile<br/>(sandbox)"]
    profile --> propose["model proposes<br/>DatasetSpec"]
    propose --> dryrun["dry-run, parse rates<br/>(sandbox)"]
    dryrun -. "parse rate under 98%,<br/>up to 3 repairs" .-> propose
    dryrun --> approve[user approves]
    approve --> load[load into DuckDB]
```

- **Generated SQL runs in a sandbox.** A SQL guard allows read-only queries, and each query runs in
  a container without network or secrets that sees one dataset
  ([ADR 0009](docs/adr/0009-parse-uploads-in-sandbox.md),
  [ADR 0011](docs/adr/0011-sql-per-request-sandbox.md)).
- **Answers are checked by code.** Numbers must come from query results, periods must fall inside
  the data, joins must not double-count, and unparseable values withhold the answer. Failed checks
  get two repairs, then the agent abstains ([ADR 0007](docs/adr/0007-code-first-verification.md)).

```mermaid
flowchart LR
    plan --> agent
    plan -. "ambiguous, interactive" .-> clarify -.-> plan
    agent <--> tools
    agent -- submit_answer --> verify
    verify -- pass --> answer
    verify -- "fail, repairs left" --> agent
    verify -- "fail, none left" --> abstain
```

- **Deeper questions, computed by code.** "Why did revenue drop?", trends, forecasts, outliers,
  correlations, and statistical tests run as fixed analyses: the model picks one, code computes it
  in the sandbox, and the answer shows where a change happened, never a guessed cause. A button
  asks "why did it change?" under any answer over time
  ([ADR 0051](docs/adr/0051-fixed-analyses.md), [ADR 0065](docs/adr/0065-statistical-tests.md)).
- **Open questions become a short report.** For "How is the business doing?", deep analysis plans
  up to 6 parts, runs each as a checked run, and writes a report. Code traces every number in the
  report back to those runs. It is early: on a synthetic shop, its reports found the planted effect
  for 2 of 5 open questions ([ADR 0062](docs/adr/0062-deep-analysis.md)).
- **Findings before the first question.** After an upload, insight cards show large changes,
  trends, and unusual days. The model only names the columns that matter; code computes the
  findings ([ADR 0061](docs/adr/0061-insight-cards.md)).
- **Results leave in full.** A query's whole result downloads as CSV (up to 1,000,000 rows),
  re-run in a sandbox from the stored query; charts download as PNG or SVG
  ([ADR 0032](docs/adr/0032-result-export.md)).
- **Deleting a dataset removes it everywhere the app stores it**: files, builds, checkpoints, and
  every row about it. Only the spend ledger and audit log stay
  ([Operations](docs/operations.md#deleting-a-dataset)).

## Evaluation

Two benchmarks, run with the full pipeline from raw files and Groq `gpt-oss-20b` unless noted.
Neither dataset is in this repository. Details, the history of changes, and caveats are in
[docs/eval](docs/eval/README.md).

### DataMate: messy Vietnamese retail data

Scored +1 correct, −1 wrong, 0 abstained. The dataset is from challenge.zalo.ai, used for
non-commercial, educational purposes under its rules, and is not redistributed.

| Set | Correct | Wrong | Abstained | Score | Cost |
|---|---|---|---|---|---|
| 150 dev questions (24 shops), v0.1.0 | 62% | 27% | 11% | +53 | $0.38 |
| 150 holdout questions (6 unseen shops, run once), v0.1.0 | 60% | 31% | 9% | +44 | $0.30 |
| Same 150 dev questions, 2026-11-24 | 68% | 23% | 9% | +67 | $0.28 |
| Same 150 dev questions, one-shot text-to-SQL baseline, 2026-11-24 | 50% | 22% | 28% | +42 | $0.14 |
| Same 150 dev questions, 2026-11-30 | 72% | 21% | 7% | +76 | $0.31 |
| Same 150 dev questions, Gemma 4 12B on one RTX 5090, 2026-11-13 | 66% | 29% | 5% | +56 | GPU only |

- **Each row is one run**, and gaps under about 10 points are noise. Holdout is within noise of
  dev.
- **Against the baseline, the agent adds +25**, mostly by answering more questions (137 against
  108) rather than by answering them better (74% of answers right against 69%). The baseline reads
  the same prepared data and the whole rulebook, writes one query, and answers from it. It abstains
  when the model wants a second query.
- **A 12B open-weight model served locally with vLLM** matched Groq `gpt-oss-20b` run the same day
  (+56 each).

### InfiAgent-DABench: other domains

[InfiAgent-DABench](https://github.com/InfiAgent/InfiAgent) (ICML 2024) asks 257 questions about 52
English CSV files. The files were split into dev and test before any result was seen. Accuracy
counts every question, so an abstention is a miss.

| Set | First run, 2026-12-23 | After the fixes, 2026-12-26 |
|---|---|---|
| Dev (118 questions) | 41.5% | 58.5% |
| **Test (139 questions)** | **36.7%** | **55.4%** |
| All (257 questions) | 38.9% | 56.8% |

- **What was wrong:** numbers were read the Vietnamese way, so `12.345` became 12345, and date
  formats such as `Mar 05, 2016` were left empty. Now code infers how each column writes numbers and
  dates from all of its values ([ADR 0064](docs/adr/0064-column-locale.md)).
- **What the gain is made of:** 39 of the 46 extra correct answers come from that fix, and 7 from a
  larger output limit in the step that converts answers to the benchmark's format.
- **How far to trust it:** the faults were found and fixed on dev only, and test traces were never
  read, but the second test number is a re-run. Each column is one run, and the 95% interval for the
  second test run is 47–63%. A later fix changed how 4 dev columns are read, which would likely
  cost dev 2 questions; the test files were not affected.
- **Next to published results:** the paper reports 60.7% for gpt-3.5-turbo and 79.0% for gpt-4.
  The comparison is loose: their agents run Python, while this one has SQL and fixed analyses, and
  the models are from different years.
- **Still weak:** on the test split, 0 of 8 machine learning questions and 12 of 36 distribution
  questions were right.

## Documentation

- [Architecture](docs/architecture.md)
- [Operations](docs/operations.md): running without Compose, time travel, golden reruns, alerts
- [Evaluation results](docs/eval/README.md)
- [Threat model](docs/threat-model.md)
- [Decision records](docs/adr/README.md)
- [Plan and roadmap](docs/plan.md)
- [Current progress](docs/progress.md)
- [Learning notes, in Vietnamese](docs/learning/README.md)

## Development

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12.

```bash
uv sync
uv run pytest
uv run ruff check .
uv run pyright          # src, eval, sandbox, and scripts
```

Tests that need Postgres are skipped unless `DA_AGENT_TEST_POSTGRES_URL` is set; each test runs in
its own schema. To run the backend without Compose, and for the operator tools, see
[Operations](docs/operations.md).

The project was built with Claude Code. `CLAUDE.md`, `.claude/settings.json`, the hooks, agents,
and the `tdd` and `agent-architecture` skills are part of the repo. Third-party skills are not
committed; restore them if you want the same setup (needs Node):

```bash
npx skills experimental_install          # the versions pinned in skills-lock.json
playwright-cli install --skills          # from @playwright/cli, for browser checks of the UI
```

## Running the web UI

The UI needs Node 22: React, Tailwind CSS, and shadcn/ui components
([ADR 0027](docs/adr/0027-tailwind-and-shadcn-ui.md)). In development Vite proxies `/v1` to the
API, so both share one origin.
Set `DA_AGENT_API_URL` if the API is not on `http://127.0.0.1:8000`.

```bash
cd web
npm ci
npm run dev          # http://localhost:5173; open a login link (the API needs
                     # DA_AGENT_PUBLIC_URL=http://localhost:5173)
npm test             # unit tests (vitest)
npm run build        # type-check and bundle into web/dist
```

## License

[Apache-2.0](LICENSE). Third-party material and its licenses: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
