# Insight Cards Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When a dataset becomes ready, its conversation opens with up to 3 cards (a monthly
change, a trend, unusual days) computed by code from column roles a model names once.

**Architecture:** `ingestion.insight_roles` (model step like status groups) writes
`DatasetSpec.insight_roles`; `worker.insights.compute_cards` builds SQL from the roles and runs
existing fixed analyses through `SandboxDataset.stats`; the ingest and build jobs store the cards in
`summary["insights"]`; the web shows them in `EmptyState`.

**Tech Stack:** Python 3.12, pydantic, sqlglot, DuckDB; React + TypeScript (vitest).

**Spec:** [2026-12-01-insight-cards.md](2026-12-01-insight-cards.md)

## Global Constraints

- At most 3 cards; change kept at |change| >= 10%, trend needs >= 6 whole months (last 12),
  outliers 1 to 5 days over the last 365 days of data (>= 30 days). Module constants.
- Roles: at most 4 dimensions, label 1 to 40 characters, at most 10 candidate tables of >= 30 rows.
- No model text becomes SQL; identifiers quoted by code; SQL passes the guard.
- Any failure leaves the dataset without cards, never failed.
- No DataMate code in `src/` or `web/`. Commit only when the user asks.

## Review Focus

- A dataset whose roles name a column the rebuilt spec dropped: roles dropped, build kept. Test in Task 2.
- A date column that is a TIMESTAMP, or data shorter than two whole months: no change card, no crash. Test in Task 3.
- `counted` given for a table without a group column is refused. Test in Task 1.
- A label with markup is shown as text. Test in Task 4.
- A stats call that raises `QueryError` or returns an error skips that finding only. Test in Task 3.

---

### Task 1: Roles in the spec and the roles step

**Files:**
- Modify: `src/da_agent/ingestion/spec.py` (`MeasureRole`, `InsightRoles`, `DatasetSpec.insight_roles`)
- Create: `src/da_agent/ingestion/insight_roles.py`
- Test: `tests/unit/test_insight_roles.py`

**Interfaces:**
- `InsightRoles(table: Identifier, date: Identifier, measure: MeasureRole(column, label),
  dimensions: list[Identifier] (max 4), counted: list[StatusLabel])`.
- `roles_candidates(report: BuildReport) -> list[TableCandidate]`;
  `check_roles(data: object, report: BuildReport) -> tuple[InsightRoles | None, list[str]]`;
  `propose_insight_roles(report, documents, llm, *, run_id, budget=None, max_attempts=3) ->
  InsightRolesResult(roles: InsightRoles | None, attempts, problems, error, none_reason)`.

- [ ] **Step 1: Failing tests** (fake LLM as in `test_status_groups.py`):
  `test_tables_with_a_date_and_a_number_are_candidates` (a table without a date, or under 30 rows,
  is not); `test_a_good_reply_becomes_roles`; parametrized `test_bad_roles_are_problems` (unknown
  table, date not a date, measure text, dimension a number, 5 dimensions, `counted` without a group
  column, a label of 41 chars, a dimension equal to the measure); `test_none_is_a_reply`;
  `test_problems_go_back_once`; `test_an_empty_reply_is_asked_again`; `test_no_candidate_no_call`;
  `test_cell_values_and_documents_are_framed_as_data`.
- [ ] **Step 2: Run** `uv run pytest tests/unit/test_insight_roles.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement**, reusing `_parse`, `FRAME_TAG`, and the prompt framing of
  `status_groups` (import them; do not copy).
- [ ] **Step 4: Run** the tests and `tests/unit/test_dataset_spec.py`. Expected: PASS.

### Task 2: Run the step in the pipeline, keep roles on rebuilds

**Files:**
- Modify: `src/da_agent/ingestion/pipeline.py` (`PreparedDataset.insight_roles`, a step after
  `_add_status_groups` in `prepare_dataset`; `rebuild_dataset` keeps valid roles)
- Test: `tests/unit/test_prepare_pipeline.py`

**Interfaces:**
- `roles_fit(roles: InsightRoles, report: BuildReport) -> bool` in `insight_roles.py`.
- `prepare_dataset` sets `spec.insight_roles` when the step returns roles and the spec has none;
  no rebuild is needed (roles do not change the build).

- [ ] **Step 1: Failing tests:** `test_prepare_adds_roles_after_status_groups` (scripted LLM
  replies: spec, status groups, roles); `test_a_failed_roles_step_keeps_the_dataset`;
  `test_a_spec_with_roles_makes_no_roles_call`; `test_roles_naming_a_missing_column_are_dropped`.
- [ ] **Step 2–4:** run, implement, run `uv run pytest tests/unit -q`. Expected: PASS.

### Task 3: Compute the cards

**Files:**
- Create: `src/da_agent/worker/insights.py`
- Modify: `src/da_agent/worker/datasets.py` (`IngestHandler`, `BuildHandler`: after `_install`,
  `summary["insights"] = insights_summary(...)`)
- Test: `tests/unit/test_insights.py`

**Interfaces:**
- `base_sql(roles: InsightRoles, group_column: str | None) -> str`.
- `whole_months(start: dt.date, end: dt.date) -> list[tuple[dt.date, dt.date]]`.
- `compute_cards(dataset: StatsDataset, roles: InsightRoles, report: BuildReport) -> dict` returning
  `{"cards": [...], "roles": {...}}` or `{"cards": [], "reason": str}`.
- `insights_summary(runner: QueryRunner, datasets_root: Path, dataset_id: str, spec: DatasetSpec,
  report: BuildReport) -> dict` (opens `SandboxDataset`, never raises).

- [ ] **Step 1: Failing tests** with a fake `StatsDataset` recording calls and returning scripted
  `StatsResult`s, plus one in-process test using `run_stats` on a small DuckDB file:
  `test_base_sql_quotes_names_and_filters_counted_groups` (parse with sqlglot; `"Doanh thu"` quoted);
  `test_whole_months_need_the_first_and_last_day`; `test_a_change_under_ten_percent_is_left_out`;
  `test_cards_are_ranked_and_capped_at_three`; `test_a_failed_or_refused_analysis_skips_only_it`;
  `test_short_data_gives_no_change_or_trend`; `test_the_measure_label_is_the_cards_y`;
  `test_no_roles_gives_a_reason`; `test_insights_summary_never_raises`.
- [ ] **Step 2–4:** run, implement, run `uv run pytest tests/unit -q`. Expected: PASS.

### Task 4: Cards in the conversation's empty state

**Files:**
- Modify: `web/src/api.ts` (`DatasetSummary.insights` type), `web/src/Conversation.tsx`
  (`EmptyState`), `web/src/i18n/en.ts`, `web/src/i18n/vi.ts`
- Create: `web/src/insights.ts` (cards from a dataset, follow-up question per card),
  `web/src/insights.test.ts`

- [ ] **Step 1: Failing tests:** `insightCards(dataset)` returns the cards of a ready dataset and
  none for a missing or malformed `insights`; `cardQuestion(card, m)` gives the change, trend, and
  outlier questions in both languages; a label like `<b>x</b>` stays plain text in the question.
- [ ] **Step 2–4:** run `cd web && npx vitest run src/insights.test.ts`, implement, then
  `npx vitest run && npm run -s typecheck`. Expected: PASS.

### Task 5: Synthetic shop check ($0), docs, ask

**Files:**
- Modify: `eval/analysis/spec.json` (roles, status groups), `eval/analysis/run.py` (`--build-only`
  also computes and prints cards)
- Create: `docs/adr/0061-insight-cards.md`, `docs/learning/34-<slug>.md`
- Modify: `docs/adr/README.md`, `docs/learning/README.md`, `docs/eval/README.md`, `docs/progress.md`,
  the design status

- [ ] **Step 1:** add roles to `spec.json`; run `uv run python -m eval.analysis.run --output-dir
  eval/reports/insights-build --build-only` (Docker). Expected: a change card October vs September
  led by Q1, an outliers card with 2026-02-21; record whether a trend card appears.
- [ ] **Step 2:** full suite, lint, web tests, one Docker test computing cards
  (`tests/security/test_sandbox_stats.py` style or an integration test).
- [ ] **Step 3:** docs.
- [ ] **Step 4:** ask the user before the roles step on the synthetic shop and 24 dev builds
  (about $0.10).
