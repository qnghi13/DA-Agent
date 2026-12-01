# Deep analysis: an open question split into parts, each answered and checked, then a report

**Status:** approved (2026-12-01) and built; [ADR 0062](../adr/0062-deep-analysis.md), plan in
[2026-12-01-deep-analysis-plan.md](2026-12-01-deep-analysis-plan.md). Approach A chosen by the user. Project D of B, C, D
([analysis tools](2026-11-26-analysis-tools.md), [insight cards](2026-12-01-insight-cards.md)).

## Why

People who do not work with data ask open questions:

- "How is the business doing this quarter?"
- "Why is profit down?"
- "Which branch should I worry about?"

One run answers one question with a value, a table, or one analysis. An open question needs
several, such as the total and its change, where it changed, the trend, and unusual days, and then
a short report that ties them together. The user should be able to open every part and see where
each number came from.

**When (Claude's call, open to correction):** only when the user turns on "Deep analysis" in the
composer. A deep run costs several runs, so the user chooses it knowingly.

## Prior art

- **Orchestrator and workers:** OpenAI Deep Research and Anthropic's multi-agent research system.
  A lead step plans sub-tasks, workers answer them, and a last step writes the report from what
  the workers returned.
- **InsightPilot (EMNLP 2023):** an LLM chooses analysis actions, and an engine computes them.
- **ThoughtSpot change analysis:** a later step drills into what an earlier one found.
- **The common thread:** the model plans and writes, workers compute, and the report cites what
  the workers found. Here the worker is the existing run graph with its checks.

## Goals, non-goals, anti-goals

**Goals:**
- A deep run plans 1 to 6 parts. Each part is answered by the existing graph with its verify,
  repair, guards, and fixed analyses. A part sees the parts before it, so it can drill down.
- The report has a summary, one finding per part that answered, and what the data cannot tell. Code
  checks that every number in it comes from the parts.
- The user sees the plan and progress while it runs, and can open each part's answer, charts, and
  queries afterwards.
- A deep run stays a run: cancel, feedback, export, the HTML report, and conversation memory work
  as they do for other runs.

**Non-goals in this version:**
- Running parts in parallel.
- Re-planning after a part answers: the plan is fixed when it is made.
- Time travel (fork) and golden reruns of a deep run: they are refused.
- Choosing the deep mode automatically.
- An eval set with graded answers: hand reading on the synthetic shop first.

**Anti-goals:**
- **A report with a number no part returned.** If the report cannot be checked, code writes it
  from the parts instead.
- **A long report a shop owner does not read.** The summary is at most 600 characters.

## Approaches

| | Approach | Trade-off |
|---|---|---|
| **A (chosen)** | A planning call splits the question; the existing graph answers each part in order with its own checkpoint; a report call writes from the parts; code checks the report's numbers | Reuses every check; each part can be inspected; one more job path and a progress view |
| B | One run with more iterations, the model calls tools itself and writes a report | Least code; the current model lost track over many steps, and verify does not fit a long answer |
| C | Code runs a fixed playbook from the insight roles; the model only writes | Cheap and certain; answers one kind of question only |

## Design

### 1. Request

- `RunRequest.deep: bool = False`.
- `deep` together with `analysis_kind` is refused with 422. A deep run always offers analyses and
  charts.
- The payload gains `"deep": true`.
- The run view returns `deep`, so the web shows the deep progress before any result.
- Fork (time travel) and golden rerun of a deep job raise a clear error. They are operator
  command-line tools, not API routes, so the error is `DeepRunNotSupported`, which those tools
  report.

### 2. The deep graph (`da_agent.agent.deep`)

A small LangGraph graph on the same Postgres checkpointer, so a killed worker resumes it:

```
plan -> part (repeats until every part is done) -> report -> END
```

- **Thread ids.**
  - The graph's thread is the job id.
  - Each part runs `run_graph` with thread `"<job id>:part-<n>"`, so a part stopped midway resumes
    from its own checkpoint.
  - Costs go under the job id, so the job's budget covers every call.
- **State, small and serializable:**
  - `question`;
  - `parts`: the planned questions and analysis kinds;
  - `results`: each part's result JSON, appended by the `part` node;
  - `report`;
  - `plan_problems`.
- **Limits:**
  - `MAX_PARTS = 6`.
  - One stop token for the whole job, with deadline `DEEP_SECONDS = 900`.
  - The job's money limit is `deep_run_budget_usd` (default 1.00, env
    `DA_AGENT_DEEP_RUN_BUDGET_USD`), capped by what the workspace has left today. Normal runs keep
    `run_budget_usd`.
- **Stopping early.** A part that runs out of budget or time stops the remaining parts. They are
  marked `skipped`, and the report is written from what finished.

### 3. Plan (`da_agent.agent.deep_plan`)

**Input to the call:**
- the question;
- the dataset's tables and columns, in the same compact description the agent prompt uses;
- the insight roles when the spec has them (measure label, date, dimensions);
- the run's documents (data rules and memory), framed as data.

**The reply:**

```json
{"parts": [{"question": "...", "analysis": "explain_change" | "trend" | ... | null}]}
```

**Code checks:**
- 1 to 6 parts;
- each question 5 to 300 characters;
- no two questions the same after trimming and lowercasing;
- `analysis` is a `StatsKind` or null.

**Retries and fallback:**
- Problems go back as feedback, and an empty reply is asked again, within 3 attempts.
- If the plan still fails, the deep run has one part: the original question. Its
  `plan_problems` say why, and the run is not failed.

**The prompt asks for:**
- parts that each answer one concrete question in the question's language, with periods named
  from `as_of`;
- the overall figure first, then where it changed, then why or what is unusual;
- an analysis kind only where a part needs one;
- no part about data the tables do not hold.

### 4. Parts

Each part calls `run_graph` with:
- `question`: the part's question;
- `as_of`: the job's;
- `charts=True`, `analysis=True`, and `analysis_kind`: the part's kind;
- documents: the job's documents, plus the earlier parts as earlier turns, in the existing
  memory turn format (ADR 0030).

**Events.** A part's events are wrapped as `{"type": "part", "part": n, "event": {...}}`. The
deep graph adds:
- `{"type": "deep_plan", "parts": [...]}`;
- `{"type": "part_done", "part": n, "stop_reason": ...}`;
- `{"type": "report"}`;
- `{"type": "done"}`.

### 5. Report (`da_agent.agent.deep_report`)

**Input to the call:** the question, and for each finished part:
- its question;
- its formatted answer and reason;
- each analysis summary and notes;
- its stop reason.

The answer language comes from `question_language` (ADR 0047).

**The reply:**

```json
{"summary": "...", "findings": [{"part": 1, "text": "..."}], "caveat": "..."}
```

- `summary`: at most 600 characters.
- Each finding: at most 300 characters, and at most one per part, naming a part that answered.
- `caveat`: at most 300 characters, saying what the data cannot tell.

**Number check (code).**
- **Reading numbers from the text:**
  - Every number written in the summary, findings, and caveat is read, with both decimal
    conventions ("82,4" and "82.4", "1.234.567" and "1,234,567").
  - Scale words are applied: nghìn, k, triệu, tr, M, tỷ, B.
  - A `%` sign marks a percent.
  - Dates and years are skipped: YYYY-MM-DD, DD/MM, M/YYYY, a 4-digit year from 1900 to 2100,
    and a month number after "tháng" or "month".
- **When a number is kept:** one of its readings traces to the parts' numbers, using `traces` with
  the tolerance of its written digits. The parts' numbers are their answer numbers and the numbers
  of their query and analysis records. A finding checks against its own part; the summary and
  caveat check against all parts.
- **On failure:**
  - Untraced numbers go back as feedback, once.
  - If the report still fails, or the call fails, code writes the fallback report: each part's
    question and formatted answer, with `fallback: true`.

**The run's result** is an ordinary `AgentResult` JSON, so existing readers keep working:

- `answer`: kind `text`, whose value is the summary, the findings, and the caveat as plain text;
- `steps` and `queries`: every part's, in order. Export indexes and the HTML report work on them.
- `stop_reason`: `answered` when at least one part answered, otherwise the first part's reason.

It also gains a `deep` key, which `result_from_json` ignores:

```json
{"parts": [{"question", "analysis", "stop_reason", "answer", "steps": [start, end],
            "queries": [start, end]}],
 "summary", "findings", "caveat", "fallback", "plan_problems"}
```

### 6. Web

**Composer.** A "Deep analysis" toggle beside the send button. It is off by default and resets
after each send. Its tooltip says the run asks several questions and takes longer.

**While running.** The plan shows as a checklist: done parts are ticked, and the current part
shows its activity line, using the same trail reducer on the unwrapped event.

**When done:**
- the summary;
- one card per part: the finding, then "Show part" opens the part's answer, charts, and analysis
  cards. It reuses the run rendering on a view of the result cut to the part's steps and queries;
- the caveat;
- a line when the report is the fallback ("Report written from the parts directly").

**Language.** Wording comes in en and vi.

### Trust and limits

- **Model input.** The plan and report prompts frame cells, documents, and part answers as data.
- **No new SQL path.** Parts run through the existing graph and its guard.
- **Numbers.** Numbers in the report are checked by code, and the fallback has no model text.
- **Sizes.** State and results hold bounded previews only, as runs do (the query results are
  already bounded).
- **Spend.**
  - A deep run is about 2 + 6 runs at most, worth about $0.03 to $0.06 on Groq `gpt-oss-20b`.
  - Its limit is `deep_run_budget_usd`, under the workspace's daily budget.

### Measuring

**$0 checks:**
- Unit tests with fake LLMs for the plan checks, the report number check (both decimal
  conventions, scale words, dates skipped), the fallback, and the deep graph order.
- Resume after a kill between parts.
- Events, the API refusals, and the web pieces.

**Real calls (ask first):**
- 5 open questions on the synthetic shop (`eval/analysis`), about $0.05 to $0.15 in all.
- Read by hand: whether the report names the planted effects (the October drop led by Q1, the
  21/02 spike, the drinks growth), any untraced number that passed, and any wrong claim.

## Builder check (self, no subagent)

These calls were settled without the user, and are listed so they can be checked:

- **1 to 6 parts, not 3 to 6.** A simple question asked in deep mode should not be padded.
- **Parts run in order and see earlier parts,** so a part can drill into what the one before it
  found. Running them in parallel would lose that.
- **A failed plan falls back to one part** rather than failing the run.
- **The deep budget is a separate setting,** because 8 calls do not fit the $0.25 run limit on
  pricier models.
- **Fork and golden rerun are refused** rather than half-supported.

## Left to the builder

- The wording of the prompts and the UI.
- The exact checklist layout.
- The test fakes.
