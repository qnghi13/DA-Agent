# Balance Analysis Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `analyze(kind="balance")`: the model gives signed movements, code returns what remains
at the end of a day, by item and group, with ages.

**Architecture:** A pure function in `da_agent.storage.balance` computes on a DataFrame; `run_stats`
dispatches to it in the sandbox; `StatsRun` carries `as_of`, `opened`, `ages`; the Worker checks
arguments in `parse_analyze`; prompts gain text only when `analyze` is offered; the web gains a
headline.

**Tech Stack:** Python 3.12, pandas, DuckDB, pydantic, sqlglot; React + TypeScript (vitest).

**Spec:** [2026-12-01-balance-analysis.md](2026-12-01-balance-analysis.md)

## Global Constraints

- Runs without `analyze` send byte-identical requests (`REQUESTS_WITHOUT_ANALYSIS` hash test).
- No DataMate-specific code in `src/` or `web/`; the question set lives in `eval/`.
- Limits: `dimensions` 0–2 for balance, `ages` 1–5 strictly increasing positive ints, table at
  most 50 rows (`MAX_TABLE_ROWS`).
- Amounts rounded to 2 digits, whole numbers stay whole (reuse `stats.cell` / `rounded`).
- Commit only when the user asks (CLAUDE.md).
- Reply to the user in Vietnamese; code and docs in English; note 33 in Vietnamese.

## Review Focus

- `x` as text such as `'2025-11-12 15:30:00'` (VARCHAR in a CTE) is read as a timestamp and cut
  correctly. Test in Task 1.
- `y` as DECIMAL or with NULLs mixed in. Test in Task 1.
- An item with movements only after `as_of` is not an open item and not negative. Test in Task 1.
- `as_of` earlier than every movement refuses with the earliest date. Test in Task 1.
- `ages` given without `opened`, or `opened` without dimensions, is refused before any sandbox.
  Test in Task 3.

---

### Task 1: The balance computation

**Files:**
- Create: `src/da_agent/storage/balance.py`
- Modify: `src/da_agent/storage/stats.py` (`KINDS`, `run_stats` kwargs and dispatch)
- Test: `tests/unit/test_balance.py`

**Interfaces:**
- Produces: `balance(frame: pd.DataFrame, x: str, y: str, dimensions: Sequence[str], as_of:
  dt.date, opened: str | None = None, ages: Sequence[int] = ()) -> dict[str, Any]` returning
  `{"kind": "balance", "summary", "table", "notes"}` or raising `StatsError`.
- `run_stats(..., as_of: dt.date | None = None, opened: str | None = None, ages: Sequence[int] =
  ())`; kind `"balance"` without `as_of` raises `StatsError("balance needs as_of ...")`.
- Note codes: `later_left_out` (rows), `missing_left_out` (rows), `no_item` (rows),
  `negative_items` (items, total), `no_group` (items, total), `group_changed` (items),
  `no_opened` (items).

- [ ] **Step 1: Write the failing tests** (in-process DuckDB as `test_stats.py` does, through
  `run_stats(..., "balance", ...)`):

```python
# Debt fixture: orders O1 (C1, 100 on 2025-11-10), O2 (C1, 50 on 11-11), O3 (C2, 80 on 11-12),
# O4 (NULL customer, 30 on 11-12), O5 (C2, 40 on 11-13);
# payments O1 -100 on 11-11 09:00, O2 -20 on 11-12 15:30, O3 -100 on 11-12 08:00 (overpaid),
# O2 -30 on 11-13 10:00.
MOVES = "SELECT day AS at, total AS amount, order_id, customer, day AS opened FROM orders " \
        "UNION ALL SELECT p.paid_at, -p.amount, p.order_id, o.customer, o.day FROM payments p " \
        "JOIN orders o USING (order_id)"

def test_a_balance_counts_every_movement_up_to_the_end_of_the_day(db):
    r = run_stats(db, "balance", MOVES, "at", "amount", dimensions=["order_id"],
                  as_of=dt.date(2025, 11, 12), data_start=None, data_end=None)
    assert r["summary"]["total"] == 60        # O2 30 (15:30 payment counts) + O4 30
    assert r["summary"]["open_items"] == 2
    assert r["summary"]["left_out_later"] == 2   # O5 and the 11-13 payment
    assert r["summary"]["negative_items"] == 1 and r["summary"]["negative_total"] == -20

def test_groups_add_open_items_and_keep_the_empty_group(db):
    r = run_stats(..., dimensions=["order_id", "customer"], as_of=dt.date(2025, 11, 12))
    assert r["table"]["columns"] == ["customer", "balance", "items"]
    assert r["table"]["rows"] == [["C1", 30, 1], [None, 30, 1]]   # C2 only overpaid
    assert r["summary"]["groups"] == 1                            # named groups with a balance
    assert any(n["code"] == "no_group" for n in r["notes"])

def test_ages_bucket_open_items_by_days_since_opened(db):
    r = run_stats(..., dimensions=["order_id"], as_of=dt.date(2025, 11, 12),
                  opened="opened", ages=[0, 1])
    assert [(a["label"], a["total"], a["items"]) for a in r["summary"]["ages"]] == [
        ("0", 30, 1), ("1", 30, 1), ("over 1", 0, 0)]               # O4 0 days, O2 1 day

def test_without_dimensions_the_query_is_one_balance(db): ...   # one item: the sum of counted
    # movements, 100+50+80+30-100-20-100 = 40, open_items 1

def test_text_timestamps_and_decimal_amounts_are_read(db): ...   # CAST(at AS VARCHAR), CAST(amount AS DECIMAL(12,2))
def test_rows_without_a_date_amount_or_item_are_left_out_with_notes(db): ...
def test_an_item_seen_only_after_the_day_is_not_counted(db): ...
def test_a_day_before_every_movement_is_refused(db):
    with pytest.raises(StatsError, match="2025-11-10"): run_stats(..., as_of=dt.date(2025, 1, 1))
def test_the_table_keeps_the_largest_fifty(db): ...   # 60 items -> 50 rows, truncated True
def test_balance_needs_as_of(db): with pytest.raises(StatsError, match="as_of"): ...
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_balance.py -q`. Expected: FAIL (no kind).
- [ ] **Step 3: Implement.** `x` through `pd.to_datetime(errors="coerce")` (timezone dropped);
  counted rows: `x.normalize() <= as_of`. `y` through `numbers()`. Open items: per-item sum
  `> 0`. Group of an item: value on its latest counted row (`group_changed` note when an item
  has more than one). Age: `(as_of - min(opened per item).date()).days`; bucket labels `"0–7"`
  style built from `ages` (first bucket from 0; last `"over N"`); with `ages=[0, 1]` labels are
  `"0"`, `"1"`, `"over 1"`. Sort rows by balance desc, then name with `None` last.
- [ ] **Step 4: Run** `uv run pytest tests/unit/test_balance.py tests/unit/test_stats.py -q`. Expected: PASS.

### Task 2: Carry the arguments to the sandbox

**Files:**
- Modify: `src/da_agent/runner/runner.py` (`StatsKind`, `StatsRun`)
- Modify: `sandbox/da_sandbox/__main__.py` (`run_stats`)
- Modify: `src/da_agent/storage/sandbox_dataset.py` (`stats`)
- Modify: `src/da_agent/agent/analysis.py` (`StatsDataset` protocol)
- Test: `tests/unit/test_sandbox_dataset.py`, `tests/unit/test_runner.py` (request validation),
  `tests/security/test_sandbox_stats.py` (one balance run, Docker)

**Interfaces:**
- `StatsKind` gains `"balance"`. `StatsRun` gains `as_of: dt.date | None = None`, `opened: str |
  None = Field(default=None, max_length=200)`, `ages: list[int] = Field(default_factory=list,
  max_length=5)`.
- `SandboxDataset.stats(..., as_of: dt.date | None = None, opened: str | None = None, ages:
  Sequence[int] = ())`.

- [ ] **Step 1: Failing tests:** `test_stats_sends_balance_arguments` (FakeStatsRunner sees
  `as_of`, `opened`, `ages` on the request); `test_a_stats_run_refuses_six_ages` (pydantic);
  `test_balance_runs_in_the_sandbox` (security, marked like its neighbours; skipped without Docker).
- [ ] **Step 2: Run** `uv run pytest tests/unit/test_sandbox_dataset.py tests/unit/test_runner.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** The sandbox entry reads `as_of` with its `day()` helper, `opened`
  as str or None, `ages` as ints.
- [ ] **Step 4: Run** the same tests plus `uv run pytest -m security tests/security/test_sandbox_stats.py -q`
  (after `docker build -f sandbox/Dockerfile -t da-agent-sandbox:dev .`). Expected: PASS, or the
  security test skipped with no Docker (record which).

### Task 3: The tool contract and what the model is told

**Files:**
- Modify: `src/da_agent/agent/analysis.py` (`ANALYZE_SPEC`, `ANALYSIS_GUIDE`, `AnalyzeRequest`,
  `parse_analyze`, `request_json`, `analysis_directive`, new `BALANCE_DIRECTIVE`)
- Modify: `src/da_agent/agent/tools.py` (`_analyze` passes the new fields)
- Modify: `src/da_agent/agent/planning.py:58-60` (the `analysis` field text names balance)
- Test: `tests/unit/test_analysis_tool.py`, `tests/unit/test_agent_graph.py` (hash test unchanged)

**Interfaces:**
- `AnalyzeRequest` gains `as_of: dt.date | None = None`, `opened: str | None = None`, `ages:
  tuple[int, ...] = ()`; `request_json` adds `as_of` (ISO), `opened`, `ages`.

- [ ] **Step 1: Failing tests:**

```python
def test_balance_arguments_are_read(): r = parse_analyze({"kind": "balance", "sql": S, "x": "at",
    "y": "amount", "dimensions": ["order_id", "customer"], "as_of": "2025-11-12",
    "opened": "opened", "ages": [7, 15]}); assert (r.as_of, r.opened, r.ages) == (dt.date(2025, 11, 12), "opened", (7, 15))

@pytest.mark.parametrize("change,fragment", [({"as_of": None}, "as_of"), ({"as_of": "12/11/2025"}, "as_of"),
    ({"dimensions": ["a", "b", "c"]}, "dimensions"), ({"ages": [7]}, "opened"),
    ({"opened": "o", "dimensions": []}, "item"), ({"opened": "o", "ages": [15, 7]}, "increasing"),
    ({"opened": "o", "ages": [1, 2, 3, 4, 5, 6]}, "ages")])
def test_unusable_balance_arguments_are_refused(change, fragment): ...

def test_a_balance_call_reaches_the_dataset_with_its_day():   # through execute_tool and a fake StatsDataset
def test_the_balance_directive_names_signed_movements():
    assert "balance" in analysis_directive("balance") and "UNION ALL" in analysis_directive("balance")
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_analysis_tool.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Spec properties `as_of` (string), `opened` (string), `ages` (array of
  integers, maxItems 5), each described "balance only: …"; one description sentence for
  `'balance'`. Directive text from the design. Planner text adds "balance (what remains at the
  end of a day: debt owed, stock on hand, a batch left)".
- [ ] **Step 4: Run** `uv run pytest tests/unit -q`. Expected: PASS, including
  `test_requests_without_analysis_are_unchanged` (unchanged hash). Manifest tests may pin the
  sample count; the directive sample comes from `ANALYZE_KINDS` automatically.

### Task 4: Web headline and notes

**Files:**
- Modify: `web/src/analysis.ts` (`headline` case `"balance"`)
- Modify: `web/src/i18n/en.ts`, `web/src/i18n/vi.ts` (`balanceHeadline`, method text, note codes)
- Test: `web/src/analysis.test.ts`

- [ ] **Step 1: Failing test:** a balance record with `summary {total: 60, open_items: 2,
  as_of: "2025-11-12"}` gives a headline containing the formatted total, 2, and the date, in both
  languages; note `later_left_out` translates.
- [ ] **Step 2: Run** `cd web && npx vitest run src/analysis.test.ts`. Expected: FAIL.
- [ ] **Step 3: Implement** the case and strings (Vietnamese: "Còn {total} ở {items} mục, tính
  đến hết {date}.").
- [ ] **Step 4: Run** `cd web && npx vitest run && npx tsc --noEmit`. Expected: PASS.

### Task 5: Question set, $0 checks, docs

**Files:**
- Create: `eval/splits/add_balance_set.py`
- Modify: `eval/splits/splits.json` (adds `question_sets.balance` only)
- Create: `docs/adr/0060-balance-analysis.md`, `docs/learning/33-<slug>.md`
- Modify: `docs/adr/README.md`, `docs/learning/README.md`, `docs/eval/README.md`,
  `docs/progress.md`, the design status
- Test: `tests/unit/test_splits.py` (the script is deterministic and leaves other sets alone)

- [ ] **Step 1: Failing test** for `balance_question_ids(questions, splits, size=30, per_shop=3,
  seed) -> list[str]` on a small synthetic list: only dev shops, keyword match ignoring accents,
  none from existing sets, at most `per_shop` per shop, same output for the same seed.
- [ ] **Step 2–3:** implement; run it once to write the set into `splits.json`; check with
  `git diff --stat eval/splits/splits.json` that only the new key changed.
- [ ] **Step 4: Expressiveness check ($0).** For 4 regression misses (debt count, top 3 debtors,
  aging, batch near expiry), write the movement SQL by hand against
  `eval/reports/eval-dev-1130/datasets`, run `balance` in process (`run_stats` on the DuckDB
  file), and compare with the expected answers. Report how many match and why any does not.
- [ ] **Step 5: Full suite, lint, web tests.** `uv run pytest`, `uv run ruff check .`,
  `cd web && npx vitest run`.
- [ ] **Step 6: Docs.** ADR 0060, note 33, eval README section with the $0 results, progress.
- [ ] **Step 7: Ask the user** before the two agent runs on `balance` (about $0.10–0.15).
