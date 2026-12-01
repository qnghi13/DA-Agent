# Deep Analysis Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A run with `deep: true` plans 1 to 6 parts, answers each with the existing graph, and
writes a report whose numbers code checks against the parts, shown in the web with each part
openable.

**Architecture:** `agent.deep_plan` (plan call and checks), `agent.deep_report` (report call,
number check, fallback), and `agent.deep` (a small LangGraph graph plan -> part* -> report on the
job's checkpointer, calling `run_graph` per part). `RunHandler` branches on `payload["deep"]`;
the API stores the flag; the web adds a composer toggle, a progress checklist, and a report view.

**Tech Stack:** Python 3.12, LangGraph, pydantic; React + TypeScript (vitest).

**Spec:** [2026-12-01-deep-analysis.md](2026-12-01-deep-analysis.md)

## Global Constraints

- `MAX_PARTS = 6`, part question 5 to 300 characters, summary <= 600, finding <= 300, caveat <= 300
  characters, `DEEP_SECONDS = 900`, `deep_run_budget_usd` default 1.00
  (`DA_AGENT_DEEP_RUN_BUDGET_USD`).
- The result stays an `AgentResult` JSON with an extra `deep` key; `result_from_json` ignores it.
- No model text becomes SQL; parts run only through `run_graph`.
- A plan failure gives one part (the question), never a failed run; a report failure gives the
  code-written fallback.
- No DataMate code in `src/` or `web/`. Commit only when the user asks.

## Review Focus

- A worker killed after part 2 finished: the resume does not re-plan or re-run parts 1 and 2. Test
  in Task 3.
- A part ending `llm_error`: the deep run returns `llm_error` (the job retries) and keeps finished
  parts. Test in Task 3.
- A report number written "82,4 tr" or "1.234.567" or "18%" traces; "2026-10-01", "tháng 10", and
  "2026" are not numbers to check. Test in Task 2.
- A cancelled part stops the deep run as `cancelled` with no report call. Test in Task 3.
- A part that abstains does not get a finding; a finding naming it is a problem. Test in Task 2.

---

### Task 1: Plan

**Files:**
- Create: `src/da_agent/agent/deep_plan.py`
- Test: `tests/unit/test_deep_plan.py`

**Interfaces:**
- `Part(question: str, analysis: StatsKind | None)` (pydantic).
- `check_plan(data: object) -> tuple[list[Part] | None, list[str]]`.
- `plan_parts(question, *, as_of, dataset, documents, roles: InsightRoles | None, llm, run_id,
  budget=None, max_attempts=3) -> PlanResult(parts: list[Part], attempts, problems, error)`.
  It never returns an empty list: a failure gives `[Part(question=question, analysis=None)]`.

- [ ] **Step 1: Failing tests** (scripted fake LLM): `test_a_good_reply_becomes_parts`;
  parametrized `test_bad_plans_are_problems` (no parts, 7 parts, a 4-char question, a 301-char
  question, duplicate questions after case and space folding, an unknown analysis kind, not an
  object); `test_problems_go_back_as_feedback`; `test_an_empty_reply_is_asked_again`;
  `test_a_failed_plan_is_the_question_itself` (3 bad replies, and an `LLMError`);
  `test_documents_and_cells_are_framed_as_data`; `test_roles_are_in_the_prompt_when_given`.
- [ ] **Step 2:** `uv run pytest tests/unit/test_deep_plan.py -q`. Expected: FAIL (no module).
- [ ] **Step 3:** implement. The tables come from `describe_tables(dataset)`; reuse `_parse` from
  `ingestion.status_groups` and the document framing of `prompts.render_document`.
- [ ] **Step 4:** run again. Expected: PASS.

### Task 2: Report

**Files:**
- Create: `src/da_agent/agent/deep_report.py`
- Test: `tests/unit/test_deep_report.py`

**Interfaces:**
- `PartOutcome(question, analysis, stop_reason, answer: AgentAnswer | None, queries:
  list[QueryRecord])`.
- `written_numbers(text: str) -> list[list[tuple[float, float, bool]]]`: per written number, its
  readings as (value, tolerance, percent).
- `check_report(data: object, parts: list[PartOutcome]) -> tuple[Report | None, list[str]]`.
- `Report(summary, findings: list[Finding(part: int, text)], caveat, fallback: bool = False)`;
  `fallback_report(parts, language) -> Report`; `report_text(report, parts) -> str`.
- `write_report(question, parts, *, llm, run_id, budget=None) -> Report` (1 feedback round, then
  the fallback; an `LLMError` or `RunStopped` gives the fallback).

- [ ] **Step 1: Failing tests:** `test_written_numbers_read_both_conventions` ("82,4 tr" reads
  82.4e6 with tolerance 0.05e6; "1.234.567" and "1,234,567" read 1234567; "18%" is a percent);
  `test_dates_years_and_month_numbers_are_skipped`; `test_a_report_with_traced_numbers_passes`;
  `test_an_invented_number_is_a_problem`; `test_a_finding_checks_its_own_part`;
  `test_a_finding_for_a_part_without_answer_is_a_problem`; `test_lengths_are_checked`;
  `test_untraced_numbers_get_one_more_try_then_the_fallback`;
  `test_the_fallback_lists_each_part_and_its_answer`; `test_an_llm_error_gives_the_fallback`.
- [ ] **Step 2–4:** run (FAIL), implement, run (PASS).

### Task 3: The deep graph

**Files:**
- Create: `src/da_agent/agent/deep.py`
- Test: `tests/unit/test_deep_graph.py`

**Interfaces:**
- `run_deep(question, *, as_of, dataset, documents, llm, run_id, limits, checkpointer=None,
  roles=None, on_event=None, agent_version=None, stop=None, answer_part=run_graph) ->
  AgentResult` with `deep: dict | None` on the result.
- Add `deep: dict[str, Any] | None = None` to `AgentResult` (`result_to_json` includes it;
  `result_from_json` reads it when present).
- Part thread id `f"{thread}:part-{n}"`; events as in the spec.

- [ ] **Step 1: Failing tests** with a fake `answer_part` recording calls and an `InMemorySaver`:
  `test_parts_run_in_order_and_see_earlier_parts`; `test_the_result_holds_every_part_and_a_report`
  (queries concatenated, `deep.parts[n].queries` ranges right);
  `test_resume_after_a_kill_does_not_replan_or_rerun_finished_parts`;
  `test_an_llm_error_in_a_part_returns_llm_error_and_keeps_finished_parts`;
  `test_a_cancelled_part_stops_without_a_report`;
  `test_budget_stop_skips_remaining_parts_and_still_reports`; `test_events_are_wrapped_per_part`;
  `test_a_finished_deep_run_returns_its_saved_result`.
- [ ] **Step 2–4:** run (FAIL), implement, run `uv run pytest tests/unit -q` (PASS).

### Task 4: Worker, API, settings

**Files:**
- Modify: `src/da_agent/worker/runs.py` (`RunHandler.__call__` branches to `run_deep`; `fork` and
  `rerun` raise `DeepRunNotSupported`), `src/da_agent/worker/limits.py` (`for_job(job, run_id,
  deep=False)` uses `deep_usd`), `src/da_agent/config.py` (`deep_run_budget_usd`),
  `src/da_agent/worker/__main__.py`, `src/da_agent/api/app.py` (`RunRequest.deep`, payload,
  `_run_view["deep"]`, fork and golden routes return 409), `src/da_agent/timetravel.py`,
  `src/da_agent/goldens.py` as needed.
- Test: `tests/unit/test_worker_options.py`, `tests/unit/test_run_request.py`,
  `tests/integration/test_api.py`.

- [ ] **Step 1: Failing tests:** `test_deep_and_a_forced_kind_are_refused` (pydantic);
  `test_a_deep_job_runs_the_deep_graph` (handler with a fake runner function);
  `test_a_deep_job_cannot_be_forked_or_rerun`; `test_deep_budget_is_its_own_limit`; in
  integration (Postgres): `test_a_deep_run_is_stored_and_shown`.
- [ ] **Step 2–4:** run (FAIL), implement, run `uv run pytest tests/unit -q` (PASS).

### Task 5: Web

**Files:**
- Modify: `web/src/api.ts` (`createRun(..., deep)`, `Run.deep`, `RunResult.deep`),
  `web/src/Conversation.tsx` (toggle), `web/src/components/chat/run-message.tsx` (deep progress
  and report), `web/src/i18n/en.ts`, `web/src/i18n/vi.ts`
- Create: `web/src/deep.ts`, `web/src/deep.test.ts`, `web/src/components/chat/deep-report.tsx`

**Interfaces:** `reduceDeep(trail: DeepTrail, event: SseEvent): DeepTrail`;
`deepReport(result): DeepView | null`; `partResult(result, n): RunResult` (steps and queries cut
to the part).

- [ ] **Step 1: Failing tests:** the deep trail marks parts done in order and unwraps part events
  into a per-part trail; `deepReport` returns null for a plain or malformed result;
  `partResult` cuts steps and queries by the ranges; a finding text with markup stays text.
- [ ] **Step 2–4:** `cd web && npx vitest run src/deep.test.ts` (FAIL), implement, then
  `npx vitest run && npm run -s typecheck` (PASS).

### Task 6: Checks and docs

**Files:**
- Create: `docs/adr/0062-deep-analysis.md`, `docs/learning/35-<slug>.md`
- Modify: `docs/adr/README.md`, `docs/learning/README.md`, `docs/progress.md`, the design status

- [ ] **Step 1:** full suite, lint, pyright on `src`, web tests.
- [ ] **Step 2:** docs.
- [ ] **Step 3:** ask the user before 5 real deep runs on the synthetic shop (about $0.05–0.15).
