# Schema Facts and Answer Guards Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The agent sees key and dominant-value facts per column, gets a note on timestamp bounds
that drop a day, and code fixes or sends back answers of the wrong kind.

**Architecture:** Facts come from the build report (`distinct`, `top_values`, ADR 0034) through
`SandboxDataset` into `describe_dataset`. A sqlglot reader finds date-only bounds on `TIMESTAMP`
columns; `run_sql` adds its note next to value hints, and verify sends an answer back once when its
evidence still has one. `parse_answer` turns date-shaped text into `date`; verify sends a `number`
answer to a percent question back once.

**Tech Stack:** Python 3.12, sqlglot, DuckDB, LangGraph, pytest.

**Spec:** [2026-11-30-schema-facts-and-guards.md](2026-11-30-schema-facts-and-guards.md)

## Global Constraints

- Dominant value: text column, `distinct > 12`, top count `>= 10 *` second count, and
  `>= 0.10 *` table rows. Both thresholds are module constants.
- No SQL rewriting, no model call, no change to the build.
- Datasets without the facts (old builds, `SqliteDataset`) describe and prompt exactly as before:
  same bytes.
- New verify problem kinds `timestamp` and `kind` fire at most once per run each.
- Code, comments, messages to the model in English; `uv run pytest` and `uv run ruff check .` pass.
- Commit steps run only once the user has asked for commits (CLAUDE.md); otherwise leave the
  change staged-ready and go on.

## Review Focus

- A bound already written correctly (`ts < '2026-08-15'`, `CAST(ts AS DATE) <= '2026-08-14'`,
  `ts <= '2026-08-14 23:59:59'`) gets no note. Tests in Task 2.
- A date-only bound on a `DATE` column of the same name in another table read by the query gets no
  note. Test in Task 2.
- A column with distinct counts but fewer than 13 values keeps its `values` list and gets no count.
  Test in Task 1.
- A question with "%" whose answer is already `percent`, or a repaired answer still `number`,
  passes. Tests in Task 3.
- `"13/2025"` or `"2025-13"` stays `text` (no false date). Test in Task 4.

---

### Task 1: Column facts in describe_dataset and the prompt guide

**Files:**
- Modify: `src/da_agent/storage/sqlite_dataset.py` (`Column`)
- Modify: `src/da_agent/storage/sandbox_dataset.py` (column construction)
- Modify: `src/da_agent/agent/tools.py` (`_describe_column`, `_describe_table`, new `has_column_facts`)
- Modify: `src/da_agent/agent/prompts.py` (`COLUMN_FACTS_GUIDE`, `build_system_prompt`)
- Modify: `src/da_agent/agent/graph.py:235`, `src/da_agent/agent/loop.py:114`, `src/da_agent/manifest.py:107`
- Test: `tests/unit/test_sandbox_dataset.py`, `tests/unit/test_agent_graph.py` (prompt test only if one exists for status groups; else `tests/unit/test_sandbox_dataset.py`)

**Interfaces:**
- Produces: `Column.distinct: int | None = None`, `Column.dominant: tuple[str, int] | None = None`
  (appended last, defaults keep every existing constructor valid);
  `DOMINANT_RATIO = 10`, `DOMINANT_SHARE = 0.10` in `sandbox_dataset.py`;
  `has_column_facts(dataset: Dataset) -> bool` in `tools.py`;
  `build_system_prompt(..., column_facts: bool = False)`.

- [ ] **Step 1: Write the failing tests** in `tests/unit/test_sandbox_dataset.py`:

```python
def test_describe_marks_unique_and_repeating_columns() -> None:
    # table rows=100; order_id distinct=40, line_id distinct=100, both text, no values list
    [described] = describe_tables(dataset)
    assert "order_id:VARCHAR 40 distinct" in described["columns"]
    assert "line_id:VARCHAR unique" in described["columns"]

def test_a_listed_column_gets_no_count() -> None:
    # status: text, values=["done","cancelled"], distinct=2 -> "status:VARCHAR" with no count

def test_describe_lists_a_dominant_value_as_frequent() -> None:
    # rows=1000, customer_name distinct=300,
    # top_values=[("Khách lẻ", 400), ("An", 30)] -> described["frequent"] == {"customer_name": ["Khách lẻ", 400]}

@pytest.mark.parametrize("top", [[("PN1", 60), ("PN2", 8)],     # under 10x
                                 [("A", 50), ("B", 4)]])         # under 10% of 1000 rows
def test_a_value_that_does_not_dominate_is_not_frequent(top) -> None:
    # distinct=300, rows=1000 -> "frequent" not in described

def test_a_report_without_profile_describes_as_before() -> None:
    # REPORT (no distinct, no top_values): describe_tables output equals the current one,
    # and has_column_facts(dataset) is False

def test_the_prompt_adds_the_facts_guide_only_when_asked() -> None:
    assert COLUMN_FACTS_GUIDE in build_system_prompt([], column_facts=True)
    assert COLUMN_FACTS_GUIDE not in build_system_prompt([])
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_sandbox_dataset.py -v`. Expected: the new tests FAIL.

- [ ] **Step 3: Implement.** `SandboxDataset` fills `distinct` from `ColumnBuild.distinct` and
  `dominant` by the Global Constraints rule (`top_values[0]`, `[1]`; a single top value is not
  dominant). `_describe_column(column, rows)` appends ` unique` when `distinct == rows`, else
  ` {distinct} distinct`, only for `VARCHAR` columns with no `values` and a known `distinct`.
  `_describe_table` adds `"frequent"` after `"values"`, only when some column has `dominant`.
  `has_column_facts` is true when any column has `distinct` or `dominant` set. Guide text:

```
Column facts are computed from the data. "unique" marks a column with a different value on every
row; "N distinct" marks one whose values repeat across rows, such as an order id on order lines:
count those with COUNT(DISTINCT column), also when counting only some rows, such as
COUNT(DISTINCT CASE WHEN ... THEN order_id END). "frequent" lists a value far more common than any
other in its column; it may stand for no particular entity, such as a walk-in customer or an
unknown one, so check the documents before ranking or counting it.
```

  Pass `column_facts=has_column_facts(dataset)` in `graph.py` and `loop.py`; add
  `prompts.build_system_prompt([], schema_given=True, status_groups=True, column_facts=True)` to
  `agent_prompt_samples` in `manifest.py`.

- [ ] **Step 4: Run** `uv run pytest tests/unit -q`. Expected: all PASS (manifest tests may pin
  the sample count; update them).

- [ ] **Step 5: Commit** `feat(agent): column facts, unique keys and frequent values, in the schema`

### Task 2: Timestamp bound note on run_sql

**Files:**
- Create: `src/da_agent/agent/timestamp_bounds.py`
- Modify: `src/da_agent/agent/tools.py` (`_run_sql_on`)
- Test: `tests/unit/test_timestamp_bounds.py`

**Interfaces:**
- Consumes: `Dataset.describe()` column types (`"TIMESTAMP"`), `dataset.dialect`.
- Produces: `day_dropping_bounds(sql: str, dataset: Dataset) -> list[str]`: one model-facing
  message per offending condition, empty when none or when the SQL does not parse.

- [ ] **Step 1: Write the failing tests** with a fake dataset of two tables: `payments(paid_at
  TIMESTAMP, amount BIGINT)` and `orders(paid_at DATE, total BIGINT)`:

```python
@pytest.mark.parametrize("where", [
    "paid_at <= '2026-08-14'",
    "paid_at BETWEEN '2026-08-01' AND '2026-08-14'",
    "paid_at = '2026-08-14'",
    "'2026-08-14' >= paid_at",
    "p.paid_at <= DATE '2026-08-14'",
])
def test_a_date_only_upper_bound_on_a_timestamp_gets_a_note(where): 
    sql = f"SELECT SUM(amount) FROM payments p WHERE {where}"
    [message] = day_dropping_bounds(sql, dataset)
    assert "paid_at" in message and "2026-08-14" in message

def test_the_note_names_the_next_day_for_a_range_bound():
    # "<=" and BETWEEN messages contain "< '2026-08-15'"; "=" message contains "CAST(paid_at AS DATE)"

@pytest.mark.parametrize("where", [
    "paid_at < '2026-08-15'", "paid_at >= '2026-08-01'",
    "CAST(paid_at AS DATE) <= '2026-08-14'", "paid_at <= '2026-08-14 23:59:59'",
])
def test_correct_bounds_get_no_note(where): assert day_dropping_bounds(..., dataset) == []

def test_a_date_column_of_the_same_name_gets_no_note():
    assert day_dropping_bounds("SELECT SUM(total) FROM orders WHERE paid_at <= '2026-08-14'", dataset) == []

def test_sql_that_does_not_parse_gets_no_note(): ...

def test_run_sql_joins_the_note_with_value_hints():
    # execute_tool(run_sql) on payments with "<=" bound: payload["note"] contains the message
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_timestamp_bounds.py -v`. Expected: FAIL (module missing).

- [ ] **Step 3: Implement** `day_dropping_bounds`. Parse with `sqlglot.parse_one(sql,
  read=dataset.dialect.lower())`. Timestamp columns: lower-case names of `TIMESTAMP` columns per
  table; tables read: `exp.Table` names in the query, with aliases. A condition counts when its
  column side is a bare `exp.Column` (no cast or function) resolving to a `TIMESTAMP` column of a
  table the query reads (qualified: through the alias; unqualified: any read table where that
  name is `TIMESTAMP` and none where it is `DATE`), and its literal side is a date with no time
  part (reuse `verify._text` and `DATE_TEXT`, or a local `^\d{4}-\d{2}-\d{2}$` match). Upper
  bounds: `<=`, `=`, `BETWEEN` high, and flipped `>=`. Message:

```
{column} holds date and time, so {column} <= '{day}' ends at {day} 00:00:00 and leaves out the
rest of that day; to include {day}, use {column} < '{next day}'.
```
  (for `=`: `... matches only {day} 00:00:00; use CAST({column} AS DATE) = '{day}'.`)
  In `_run_sql_on`, `notes = value_hints(...) + day_dropping_bounds(sql, dataset)`; set
  `payload["note"]` when any.

- [ ] **Step 4: Run** `uv run pytest tests/unit/test_timestamp_bounds.py tests/unit/test_value_hints.py -v`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(agent): note a date-only bound that drops the rest of a day on a timestamp`

### Task 3: Verify sends back timestamp bounds and number answers to percent questions, once

**Files:**
- Modify: `src/da_agent/agent/verify.py` (new `kind_problems`)
- Modify: `src/da_agent/agent/graph.py` (`verify_node`)
- Test: `tests/unit/test_verify_guards.py`, one graph test in `tests/unit/test_agent_graph.py`

**Interfaces:**
- Consumes: `day_dropping_bounds` (Task 2), `evidence_queries`, `state["question"]`, `state["verify_log"]`.
- Produces: `kind_problems(answer: AgentAnswer, question: str) -> list[Problem]` (kind `"kind"`);
  timestamp problems use `Problem("timestamp", ...)`.

- [ ] **Step 1: Write the failing tests:**

```python
@pytest.mark.parametrize(
    "question", ["tỉ lệ đơn huỷ là bn %", "tăng bao nhiêu phần trăm", "TANG BAO NHIEU PHAN TRAM"]
)
def test_a_number_answer_to_a_percent_question_is_a_problem(question):
    [problem] = kind_problems(AgentAnswer(kind="number", value=1.16), question)
    assert problem.kind == "kind" and "percent" in problem.message


def test_a_percent_answer_or_a_plain_question_passes():
    assert kind_problems(AgentAnswer(kind="percent", value=1.16), "bao nhiêu %") == []
    assert kind_problems(AgentAnswer(kind="number", value=5), "bao nhiêu đơn") == []
```

  Graph test (scripted LLM, as the existing verify-log test does): the first answer's evidence
  query has `paid_at <= '2026-08-14'` on a `TIMESTAMP` column, so verify sends it back with
  `verify_log` containing `"timestamp"`; the model submits the same answer again and it is
  accepted (`stop_reason == "answered"`). Same shape for `"kind"`.

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_verify_guards.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement.** `kind_problems`: answer kind `number` and the question, lower-cased
  with accents removed (NFD, drop combining marks, `đ` to `d`), contains `%` or `phan tram`.
  Message: `the question asks for a percentage; if the value is one, submit it again with kind
  'percent' and the value in percent points (12.4 for 12.4%)`. In `verify_node`, when
  `answer_problems` finds nothing and the answer is not `unanswerable`, run the two free guards
  before the probes, each skipped when its kind is already in `state.get("verify_log", [])`;
  timestamp problems come from `day_dropping_bounds` over `evidence_queries(answer, messages)`.

- [ ] **Step 4: Run** `uv run pytest tests/unit -q`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(agent): verify sends back day-dropping bounds and number answers to percent questions, once`

### Task 4: Date-shaped text answers become dates

**Files:**
- Modify: `src/da_agent/agent/answer.py` (`parse_answer`)
- Test: `tests/unit/test_answer_kinds.py`

**Interfaces:**
- Produces: `parse_answer` returns `kind="date"` with an ISO value for date-shaped `text`.

- [ ] **Step 1: Write the failing tests:**

```python
@pytest.mark.parametrize(
    "value,expected",
    [
        ("2025-01-30", "2025-01-30"),
        ("2025-07", "2025-07"),
        ("7/2025", "2025-07"),
        ("07/2025", "2025-07"),
    ],
)
def test_date_shaped_text_becomes_a_date(value, expected):
    answer = parse_answer({"kind": "text", "value_json": json.dumps(value)})
    assert (answer.kind, answer.value) == ("date", expected)


@pytest.mark.parametrize("value", ["13/2025", "2025-13", "2025-02-30", "Cà phê", "1/2/2025"])
def test_other_text_stays_text(value):
    assert parse_answer(...).kind == "text"
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_answer_kinds.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement** after validation in `parse_answer`: for `kind == "text"`, a valid
  `YYYY-MM-DD` (real calendar day), `YYYY-MM` (month 1–12), or `M/YYYY` / `MM/YYYY` becomes
  `AgentAnswer(kind="date", value=<ISO>, reason=reason)`. `D/M/YYYY` stays text: day-month order
  is ambiguous.

- [ ] **Step 4: Run** `uv run pytest tests/unit -q`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(agent): a text answer shaped as a date or month is a date`

### Task 5: $0 checks, ADR, note, progress

**Files:**
- Create: `docs/adr/0059-schema-facts-and-guards.md`, `docs/learning/32-<slug>.md` (Vietnamese)
- Modify: `docs/eval/README.md`, `docs/progress.md`, `docs/design/2026-11-30-schema-facts-and-guards.md` (status: built)

- [ ] **Step 1: Describe check.** Render `describe_tables` for the 24 dev shops in
  `eval/reports/eval-dev-1130/datasets`: count `frequent` entries (expected: "Khách lẻ" in 8
  shops, nothing else) and tokens added per shop. Same for public test v2 builds if present
  (`eval/reports/v2-grouped-rebuild`): list `frequent` entries and judge each by hand.
- [ ] **Step 2: Replay check.** Over `eval/reports/regression-1130/results.jsonl`: run
  `day_dropping_bounds` on every saved SQL (expected: biz_129 `payments.timestamp` flagged; list
  all hits and check each), and `kind_problems` plus the Task 4 conversion on the 150 saved
  answers with their questions (expected: the 3 kind misses caught; count false hits on correct
  answers, target 0).
- [ ] **Step 3: Full suite and lint.** `uv run pytest` and `uv run ruff check .`: PASS.
- [ ] **Step 4: Docs.** ADR 0059 (decision, rejected options from the design, consequences with
  the $0 numbers), note 32, `docs/eval/README.md` section with the $0 numbers, progress.
- [ ] **Step 5: Commit** `docs: schema facts and answer guards, ADR 0059 and note 32`
- [ ] **Step 6: Ask the user** before one `regression` run (about $0.31); when approved, compare
  with +76 question by question and record cost and results.
