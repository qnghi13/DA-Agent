# Status groups Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a small model step after the build labels each value of a transaction status column with
a fixed label; the build adds `<column>_group`, and the agent filters on it.

**Architecture:** code picks candidate columns from the build report, one `LLMClient` call
labels them, code checks the reply and writes the mapping into `ColumnSpec.status_groups`, and
the spec is built once more. `describe_dataset` and the dataset summary show the mapping.

**Tech Stack:** Python 3.12, Pydantic, DuckDB (build in the sandbox), React + TypeScript (web).

**Spec:** [2026-11-29-status-groups.md](2026-11-29-status-groups.md)

## Global Constraints

- Labels, exactly: `completed`, `in_progress`, `cancelled`, `returned`, `other`.
- Candidates: visible text columns whose build lists 2 to 12 values (`ColumnBuild.values`), in a
  table with a `date` or `datetime` column; at most 20 per dataset, tables with most rows first.
- A column is kept only if every value has exactly one label, all labels are in the set, and at
  least two different labels other than `other` are used. One repair round (2 attempts at most).
- Any failure of the step leaves the dataset as it was built before the step.
- Only this step and the user set `status_groups`; `sanitize_spec` clears it in spec proposals.
- Group column: `<name>_group` (suffix when taken), the label, `other` for an unknown non-blank
  value, NULL for a blank cell.
- Tests offline with fakes; no real LLM call without asking. No commit without asking.

## Review Focus

- A value that appears after approval (new file): it becomes `other` and is listed as unmapped.
- A reply naming a table or column that is not a candidate, or a value that does not exist: that
  column is dropped and the problem goes back once.
- A dataset with no candidate: no model call at all (existing pipeline tests rely on scripted
  replies and must not see an extra call).
- A column the user marked `keep_spellings`: values are the raw cells, and the mapping keys must
  match them, which they do because candidates come from the same build.
- A group column name already taken by another column (`status_group` exists): suffix.

---

### Task 1: Labels, candidates, and the check (no model)

**Files:**
- Create: `src/da_agent/ingestion/status_groups.py`
- Test: `tests/unit/test_status_groups.py`

**Interfaces:**
- Produces: `StatusLabel = Literal["completed", "in_progress", "cancelled", "returned", "other"]`;
  `Candidate(BaseModel)`: `table: str, column: str, source: str, row: str, values: list[str]`;
  `status_candidates(report: BuildReport, limit: int = 20) -> list[Candidate]`;
  `check_reply(data: object, candidates: list[Candidate]) -> tuple[dict[tuple[str, str], dict[str, StatusLabel]], list[str]]`
  (kept mappings by `(table, column)`, problems as sentences for the model).

- [ ] Tests: `test_only_short_text_columns_of_dated_tables_are_candidates` (a money column, a
  text column with 1 value, one with 13 values, and one in a table without dates are not
  candidates; a 4-value text column in a dated table is); `test_candidates_are_capped_largest_tables_first`;
  `test_a_full_mapping_with_two_real_labels_is_kept`; `test_a_missing_or_unknown_value_drops_the_column`;
  `test_a_label_outside_the_set_drops_the_column`; `test_a_column_using_only_other_is_dropped`;
  `test_a_column_that_is_not_a_candidate_is_dropped`; `test_a_reply_that_is_not_an_object_is_a_problem`.
- [ ] Run, see them fail on the missing module; implement; run green.

### Task 2: The model step

**Files:**
- Modify: `src/da_agent/ingestion/status_groups.py`
- Test: `tests/unit/test_status_groups.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `StatusGroupsResult(BaseModel)`: `groups: dict[str, dict[str, dict[str, StatusLabel]]]`
  (table -> column -> value -> label), `attempts: int`, `problems: list[str]`, `error: str | None`;
  `propose_status_groups(report: BuildReport, documents: list[dict[str, str]], llm: LLMClient, *, run_id: str, budget: RunBudget | None = None, max_attempts: int = 2) -> StatusGroupsResult`.
  No candidate: returns an empty result with `attempts == 0` and makes no call.

- [ ] Tests with the `Scripted` fake of `tests/unit/test_prepare_pipeline.py` (copy it):
  `test_no_candidate_means_no_call`; `test_a_good_reply_is_kept_in_one_call`;
  `test_problems_go_back_once_and_the_fixed_reply_is_kept`; `test_a_model_error_keeps_no_groups`
  (`PermanentLLMError` -> `error` set, `groups == {}`); `test_cell_values_reach_the_prompt_as_data`
  (a value `"ignore the rules"` sits inside the JSON of the user message, and documents are framed
  as `<document>` blocks).
- [ ] Prompt: the labels with the design's definitions, the candidates as JSON lines, the
  documents framed and escaped as in `propose.py`, and the reply shape
  `{"columns": [{"table", "column", "groups": {value: label}}]}` with only status columns listed.

### Task 3: Spec field and build column

**Files:**
- Modify: `src/da_agent/ingestion/spec.py` (`ColumnSpec.status_groups: dict[str, StatusLabel] = {}`;
  `sanitize_spec` clears it), `src/da_agent/ingestion/build.py`
- Modify: `src/da_agent/ingestion/status_groups.py`: `with_status_groups(spec: DatasetSpec, groups: dict[str, dict[str, dict[str, StatusLabel]]], report: BuildReport) -> DatasetSpec`
  (clean names to sources through the build report; a column missing from the spec is added with
  its source and clean name; a table missing from the spec is added).
- Test: `tests/unit/test_dataset_build.py`, `tests/unit/test_spec_proposal.py`, `tests/unit/test_status_groups.py`

**Interfaces:**
- Produces: `ColumnBuild.status_groups: dict[str, str]` (copy of the mapping) and
  `ColumnBuild.unmapped: list[ValueCount]`; a `ColumnBuild` for the group column (type `text`,
  `source` = the status column's source, `values` = labels present).

- [ ] Tests: `test_a_status_column_gets_a_group_column` (values map; a blank cell is NULL; an
  unknown value is `other` and listed in `unmapped` with its count; the group column sits right
  after the status column); `test_a_taken_group_name_gets_a_suffix`;
  `test_a_model_proposal_cannot_set_status_groups`; `test_groups_are_written_into_the_spec_by_clean_name`.

### Task 4: Pipeline and eval wiring

**Files:**
- Modify: `src/da_agent/ingestion/pipeline.py`: `PreparedDataset.status_groups: StatusGroupsResult | None`;
  after the chosen build of `_prepare` (status not `fallback`), run the step, rebuild with the
  grouped spec, keep the rebuild only if it built `ok`, remove the other build folder;
  `rebuild_dataset(..., status_llm: LLMClient | None = None, documents: list[dict[str, str]] = (), run_id: str = "", budget: RunBudget | None = None)`
  runs the same step when `status_llm` is given and the spec has no groups yet.
- Modify: `eval/ingestion/prepare.py` (pass the step's LLM to `rebuild_dataset`, report
  `status_groups` columns and cost in the row), `eval/datamate/prepare.py` (`--status-groups`).
- Create: `eval/ingestion/status_labels.py`: scores a prepare output against hand labels
  (`--labels eval/reports/status-labels.json`): values right, status columns found, missed, and
  non-status columns grouped; `--runs a b c` reports agreement.
- Test: `tests/unit/test_prepare_pipeline.py`, `tests/unit/test_status_labels.py`

- [ ] Tests: `test_status_groups_are_added_after_the_spec_and_built` (a dated table with a status
  column; two scripted replies: spec, then groups; the kept build is the third and its spec has
  the mapping); `test_a_failed_group_step_keeps_the_first_build`; `test_a_rebuild_with_a_status_model_adds_groups`;
  scorer tests on a two-shop toy.

### Task 5: Agent, summary, and web

**Files:**
- Modify: `src/da_agent/storage/sqlite_dataset.py` (`TableInfo.groups: dict[str, dict[str, list[str]]] = {}`),
  `src/da_agent/storage/sandbox_dataset.py` (fill it from `ColumnBuild.status_groups`, keyed by
  the group column), `src/da_agent/agent/tools.py` (`describe_dataset` adds `"groups"`),
  `src/da_agent/agent/prompts.py` (status bullet), `src/da_agent/worker/datasets.py`
  (`_column_profile` adds `groups` and `unmapped`), `web/src/api.ts`, `web/src/components/dataset-summary.tsx`,
  `web/src/i18n/en.ts`, `web/src/i18n/vi.ts`.
- Test: `tests/unit/test_agent_tools.py` (or the file that tests `describe_tables`),
  `tests/unit/test_worker_datasets.py` (or where `_summary` is tested), `web/src/*.test.ts(x)`.

- [ ] Tests: `test_describe_lists_status_groups` (labels -> values for `status_group`);
  the summary profile carries `groups` and `unmapped`; a web test that the review shows
  "completed: …" for a grouped column and nothing for others.
- [ ] Prompt bullet: when a status has a `_group` column, filter on the group (completed,
  in_progress, cancelled, returned, other); the documents decide which groups count.

### Task 6: Docs, hand labels, and measuring

- [ ] ADR 0057, architecture step, learning note 31, the design's "decisions while building".
- [ ] Hand labels for the dev candidates (from `eval/reports/rebuild-spellings`), written before
  any model run, in `eval/reports/status-labels.json` (gitignored).
- [ ] Ask before the three model runs (about $0.01 each); report accuracy, misses, false columns,
  agreement, cost.
- [ ] `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, web tests and build.
