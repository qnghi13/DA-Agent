# Statistical Tests Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `analyze` gains `compare_groups` (is a difference between groups real?) and
`distribution` (what shape is a column?), with Welch or Shapiro-Wilk unless the question names a
test.

**Architecture:** Pure functions in `da_agent.storage.hypothesis` compute on a DataFrame inside the
sandbox, and `run_stats` dispatches to them. One new argument, `test`, travels from the tool call
through `StatsRun`. The Worker checks it in `parse_analyze`. Prompts gain text only when `analyze`
is offered. The web gains headlines and notes.

**Tech Stack:** Python 3.12, scipy 1.18.1, statsmodels 0.15.0, pandas, DuckDB, pydantic; React +
TypeScript (vitest).

**Spec:** [2026-12-26-statistical-tests.md](2026-12-26-statistical-tests.md)

## Global Constraints

- No new dependency. scipy and statsmodels are already in the sandbox image.
- Runs without `analyze` send byte-identical requests: `REQUESTS_WITHOUT_ANALYSIS` in
  `tests/unit/test_agent_graph.py` does not change.
- All tests are two-sided. The threshold is `stats.SIGNIFICANCE` (0.05), always applied to the
  unrounded p-value.
- `compare_groups`: 2 to 50 groups, at least 2 rows in each. `distribution`: at least 8 values.
- `std` is the sample standard deviation. Skewness and excess kurtosis use scipy's defaults.
- scipy and statsmodels are imported inside functions, as `stats.py` does.
- No DataMate or DABench code in `src/` or `web/`. No benchmark question, row, or label in any
  committed file.
- Never read DABench test traces.
- Commit only when the user asks (CLAUDE.md), so tasks end with a checkpoint, not a commit.
- Real model calls happen only in Task 7, each after the user approves it.

## Review Focus

- **One group never varies**, such as a channel with no cancelled order, among 3 or more groups:
  Welch's ANOVA returns NaN. Expected: classical ANOVA runs, with a note. Task 1.
- **`y` is a BOOLEAN with NULLs, or holds infinity** from a division by zero. Expected: true and
  false count as 1 and 0; NULL and infinity are left out and counted. Task 1.
- **The query is already averaged per group.** Expected: a refusal that says to return one row per
  order, customer, or day. Task 1.
- **`distribution` with no `x`, or with an `x` the query does not return.** Expected: `x` is
  ignored. Tasks 1 and 2.
- **A p-value of 0.0, or a difference below 0.01, in the web card.** Expected: "p < 0.0001", and a
  value that is not shown as 0. Task 4.

---

### Task 1: The two computations

**Files:**
- Create: `src/da_agent/storage/hypothesis.py`
- Modify: `src/da_agent/storage/stats.py` (`KINDS`, `run_stats`)
- Test: `tests/unit/test_hypothesis.py`

**Interfaces:**
- Consumes from `stats.py`: `StatsError`, `Note`, `note`, `numbers`, `rounded`, `table`, `cell`,
  `SIGNIFICANCE`.
- Produces:
  - `GROUP_TESTS = ("welch", "student", "anova", "mann_whitney", "kruskal")`
  - `SHAPE_TESTS = ("shapiro", "ks", "dagostino")`
  - `compare_groups(frame: pd.DataFrame, x: str, y: str, test: str | None = None) -> dict[str, Any]`
  - `distribution(frame: pd.DataFrame, y: str, test: str | None = None) -> dict[str, Any]`
  - `run_stats(..., test: str | None = None)`. For `distribution` it does not look for `x`.
- **Summary keys, `compare_groups`:** `method`, `test`, `statistic`, `p_value`, `significant`,
  `groups`, `rows`, `highest`, `lowest`, `difference`, `difference_percent`. With 2 groups also
  `ci_low` and `ci_high`.
- **Summary keys, `distribution`:** `method`, `test`, `statistic`, `p_value`, `normal`, `shape`,
  `rows`, `mean`, `median`, `std`, `min`, `p25`, `p75`, `max`, `skewness`, `kurtosis`.
- **When a named test disagrees with the default,** either summary also has `default_test` and
  `default_p_value`. Number tracing reads the summary, not the notes, so the model can cite both.
- **Note codes and params:**

| Code | Params |
|---|---|
| `default_disagrees` | `test`, `p_value`, `default_test`, `default_p_value` |
| `welch_undefined` | none |
| `small_groups` | `count` (groups under 30 rows) |
| `large_sample` | `rows` |
| `ks_estimated` | none |
| `missing_groups` | `count`, `column` |
| `single_row_groups` | `count` |
| `rows_without_value` (exists) | `count` |

- [ ] **Step 1: Write the failing tests.** They call `run_stats` on an in-process DuckDB file, as
  `test_stats.py` does. `stats(kind, rows, **options)` is a helper that writes `rows` to a table
  and selects `g` and `v`.

```python
A = [10, 12, 14, 16, 18]
B = [20, 30, 40, 50, 60]
C = [11, 13, 15, 17, 19]
TIGHT, SPREAD = [10, 11] * 20, [10, 14, 18, 10]
DOUBLES = [2**k for k in range(12)]


def test_two_groups_get_welch_and_the_size_of_the_difference():
    s = compare(a=A, b=B)["summary"]
    assert (s["test"], s["statistic"], s["p_value"], s["significant"]) == (
        "welch",
        3.6056,
        0.0199,
        True,
    )
    assert (s["highest"], s["lowest"], s["difference"], s["difference_percent"]) == (
        "b",
        "a",
        26,
        185.71,
    )
    assert (s["ci_low"], s["ci_high"]) == (6.55, 45.45)


def test_three_groups_get_welch_anova_without_an_interval():
    r = compare(a=A, b=B, c=C)
    s = r["summary"]
    assert (s["test"], s["statistic"], s["p_value"], s["groups"]) == ("welch", 5.9493, 0.0298, 3)
    assert "ci_low" not in s
    assert r["table"]["columns"] == ["g", "rows", "mean", "median", "std"]
    assert [row[0] for row in r["table"]["rows"]] == ["b", "c", "a"]


@pytest.mark.parametrize(
    ("test", "groups", "statistic", "p"),
    [
        ("student", "ab", 3.6056, 0.0069),
        ("mann_whitney", "ab", 25.0, 0.0079),
        ("anova", "abc", 12.0556, 0.0013),
        ("kruskal", "abc", 9.5, 0.0087),
    ],
)
def test_a_named_test_is_the_one_that_runs(test, groups, statistic, p): ...


def test_a_named_test_that_disagrees_with_welch_says_so():
    r = compare(a=TIGHT, b=SPREAD, test="student")
    s = r["summary"]
    assert (s["p_value"], s["default_test"], s["default_p_value"]) == (0.0001, "welch", 0.2828)
    assert "default_disagrees" in codes(r)
    assert "default_disagrees" not in codes(compare(a=A, b=B, test="student"))


def test_a_group_that_never_varies_falls_back_to_classical_anova():
    r = compare(a=[0, 0, 0, 0], b=[0, 1, 0, 1], c=[1, 1, 0, 1])
    assert (r["summary"]["test"], r["summary"]["p_value"]) == ("anova", 0.1004)
    assert "welch_undefined" in codes(r)


def test_rows_that_cannot_count_are_left_out_with_notes():
    ...
    # rows: NULL group, "" group, NULL v, infinite v, and a group with one row, added to A and B.
    # missing_groups count 2; rows_without_value count 2; single_row_groups count 1;
    # the p-value stays 0.0199


def test_a_boolean_y_counts_as_one_and_zero():
    ...
    # a = [true, false, true, false], b = [true, NULL, true, false]: means 0.5 and 0.6667


@pytest.mark.parametrize(
    ("groups", "test", "fragment"),
    [
        ({"a": [5], "b": [7]}, None, "one row per"),
        ({"a": A}, None, "at least 2 groups"),
        ({"a": [1, 1], "b": [2, 2]}, None, "varies"),
        ({"a": A, "b": B, "c": C}, "student", "anova"),
        ({"a": A, "b": B, "c": C}, "mann_whitney", "kruskal"),
    ],
)
def test_unusable_groups_are_refused(groups, test, fragment): ...


def test_fifty_one_groups_are_refused(): ...  # match "50"


def test_a_symmetric_column_is_described():
    s = shape(range(1, 21))["summary"]
    assert (s["test"], s["statistic"], s["p_value"], s["normal"]) == (
        "shapiro",
        0.9604,
        0.5514,
        True,
    )
    assert (s["shape"], s["skewness"], s["kurtosis"]) == ("symmetric", 0.0, -1.206)
    assert (s["mean"], s["std"], s["p25"], s["p75"]) == (10.5, 5.92, 5.75, 15.25)


def test_a_skewed_column_is_not_normal():
    s = shape(DOUBLES)["summary"]
    assert (s["shape"], s["skewness"], s["kurtosis"]) == ("right-skewed", 2.0343, 2.9898)
    assert (s["statistic"], s["p_value"], s["normal"]) == (0.6336, 0.0002, False)


def test_ks_says_its_limits_and_when_shapiro_disagrees():
    r = shape(DOUBLES, test="ks")
    assert (r["summary"]["p_value"], r["summary"]["normal"]) == (0.1736, True)
    assert {"ks_estimated", "default_disagrees"} <= codes(r)


def test_dagostino_runs_when_named(): ...  # DOUBLES: statistic 18.1005, p 0.0001
def test_a_large_sample_is_noted(): ...  # 5,001 values: "large_sample"; 5,000: not
def test_too_few_or_constant_values_are_refused(): ...  # 7 values: match "8"; 8 equal: match "same"
def test_small_values_keep_their_digits(): ...  # k / 1000 for k in 1..20: mean 0.0105, std 0.005916
def test_a_distribution_ignores_x(): ...  # x="nope" runs
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_hypothesis.py -q`. Expected: FAIL, because the
  kinds are unknown.
- [ ] **Step 3: Implement `hypothesis.py` and the dispatch.** Choices the tests leave open:
  - **Welch:** `ttest_ind(high, low, equal_var=False)` for 2 groups, ordered highest mean first, and
    its `confidence_interval()`. For 3 or more, `anova_oneway(groups, use_var="unequal")`. If any of
    3 or more groups has zero variance, use `f_oneway` and add `welch_undefined`; that is then the
    default to compare with.
  - **KS:** `kstest((v - mean) / std, "norm")`. The form with `args=` raises a `TypeError` in scipy
    1.18.1.
  - **Values:** finite numbers only. A blank string is a missing group, as in `balance.py`.
  - **`measured(value)`:** 2 decimals when `abs(value) >= 1`, else 4 significant digits. Used for
    means, medians, `std`, quantiles, differences, and intervals. Statistics, p-values, skewness,
    and kurtosis use `rounded(value, 4)`.
  - **The one-row refusal** applies when every group has one row. Its text ends with "return one row
    per order, customer, or day, not one per group".
- [ ] **Step 4: Run** `uv run pytest tests/unit/test_hypothesis.py tests/unit/test_stats.py tests/unit/test_balance.py -q`.
  Expected: PASS.

### Task 2: The tool contract and the way to the sandbox

**Files:**
- Modify: `src/da_agent/runner/runner.py` (`StatsKind`, `StatsRun`)
- Modify: `src/da_agent/agent/analysis.py` (`ANALYZE_SPEC`, `AnalyzeRequest`, `StatsDataset`,
  `parse_analyze`, `request_json`)
- Modify: `src/da_agent/agent/tools.py` (`_analyze`), `src/da_agent/storage/sandbox_dataset.py`
  (`stats`), `sandbox/da_sandbox/__main__.py` (`run_stats`), `sandbox/Dockerfile` (copy
  `storage/hypothesis.py`)
- Test: `tests/unit/test_analysis_tool.py`, `tests/unit/test_sandbox_dataset.py`,
  `tests/unit/test_runner.py`, `tests/security/test_sandbox_stats.py`

**Interfaces:**
- Consumes: `GROUP_TESTS`, `SHAPE_TESTS` (Task 1).
- Produces:
  - `StatsKind` gains `"compare_groups"` and `"distribution"`.
  - In `runner.py`: `StatsTest = Literal["welch", "student", "anova", "mann_whitney", "kruskal",
    "shapiro", "ks", "dagostino"]`, and `StatsRun.test: StatsTest | None = None`.
  - In `analysis.py`: `TESTS: dict[str, tuple[str, ...]]`, keyed by kind;
    `AnalyzeRequest.test: StatsTest | None = None`.
  - `stats(..., test: StatsTest | None = None)` on `StatsDataset` and `SandboxDataset`.
  - `GUIDANCE: dict[str, str]` in `analysis.py`, keyed by kind, holding `CHANGE_GUIDANCE` and the
    two new texts. `_analyze` adds `payload["guidance"]` for any kind in it.

- [ ] **Step 1: Write the failing tests.**

```python
COMPARE = {
    "kind": "compare_groups",
    "sql": "SELECT branch, amount FROM orders",
    "x": "branch",
    "y": "amount",
}


def test_a_named_test_is_read():
    assert parse_analyze(COMPARE | {"test": "anova"}).test == "anova"


def test_no_test_means_the_default():
    assert parse_analyze(COMPARE).test is None
    # "", None, and "auto" also give None: small models fill optional arguments


@pytest.mark.parametrize(
    ("arguments", "fragment"),
    [
        (COMPARE | {"test": "shapiro"}, "welch"),  # the message lists the kind's tests
        (COMPARE | {"test": "t-test"}, "welch"),
        (COMPARE | {"kind": "distribution", "test": "anova"}, "shapiro"),
        (COMPARE | {"kind": "trend", "test": "welch"}, "compare_groups"),
    ],
)
def test_a_test_of_another_kind_is_refused(arguments, fragment): ...


def test_a_distribution_needs_no_x():
    request = parse_analyze(
        {"kind": "distribution", "sql": "SELECT amount FROM orders", "y": "amount"}
    )
    assert (request.x, request.y) == ("amount", "amount")


def test_the_contract_and_the_sandbox_know_the_same_tests():
    assert TESTS == {"compare_groups": GROUP_TESTS, "distribution": SHAPE_TESTS}
    assert set(get_args(StatsTest)) == {*GROUP_TESTS, *SHAPE_TESTS}


def test_a_comparison_reaches_the_dataset_with_its_test_and_returns_guidance():
    ...
    # call["test"] == "anova"; payload["arguments"]["test"] == "anova"; payload["guidance"] is set


def test_stats_sends_the_test(): ...  # test_sandbox_dataset.py, FakeStatsRunner
def test_a_stats_run_refuses_an_unknown_test(): ...  # test_runner.py, ValidationError
def test_group_tests_run_in_the_sandbox(runner):
    ...  # Docker: sales by branch, x="branch",
    # y="amount": status ok, summary["groups"] == 2, summary["highest"] == "Q3"


def test_a_million_values_are_described_in_the_memory_limit(runner):
    ...  # Docker: big.amount,
    # kind distribution: status ok, rows 1_000_000, a "large_sample" note
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_analysis_tool.py tests/unit/test_sandbox_dataset.py tests/unit/test_runner.py -q`.
  Expected: FAIL.
- [ ] **Step 3: Implement.** Exact copy:
  - **`test` in `ANALYZE_SPEC`** (`"type": "string"`, enum of the 8 names): "compare_groups and
    distribution only, and only when the question names a test. compare_groups: student, anova (a
    one-way ANOVA), mann_whitney, kruskal; distribution: ks (Kolmogorov-Smirnov), dagostino.
    Otherwise leave it out: the default is welch, or shapiro for distribution."
  - **`ANALYZE_SPEC` description**, two kinds after `balance`: "'compare_groups': is the difference
    in y between groups real or chance? x is the group; return one row per thing compared, such as
    an order, not averages. 'distribution': the shape of y: skewness, kurtosis, and whether it is
    normal; one row per value." The sentence "so aggregate to the level you want first" gains
    "(except for compare_groups and distribution)".
  - **Guidance, `compare_groups`:** "Give the size of the difference before the p-value.
    Significant means the difference is unlikely to be chance, not that it is large, and not why it
    is there. Not significant means the data does not show a difference, not that the groups are
    equal. A p_value of 0.0 means below 0.0001."
  - **Guidance, `distribution`:** "normal is false when the test rejects a normal distribution at
    0.05. In a large sample even a small departure is rejected, so describe the shape and skewness
    too. A p_value of 0.0 means below 0.0001."
  - `required` in the tool schema stays `kind, sql, x, y`. `parse_analyze` fills a missing `x` for
    `distribution`.
- [ ] **Step 4: Run** the tests of Step 2. Expected: PASS.
- [ ] **Step 5: Run the Docker tests** (they build their own image):
  `uv run pytest -m security tests/security/test_sandbox_stats.py -q`. Expected: PASS. If Docker is
  not available, record that they were skipped.

### Task 3: What the planner is told

**Files:**
- Modify: `src/da_agent/agent/analysis.py` (`ANALYSIS_GUIDE`, `COMPARE_DIRECTIVE`,
  `DISTRIBUTION_DIRECTIVE`, `analysis_directive`)
- Modify: `src/da_agent/agent/planning.py` (`ANALYSIS_FIELD`), `src/da_agent/agent/deep_plan.py`
  (`SYSTEM_PROMPT`)
- Test: `tests/unit/test_analysis_tool.py`, `tests/unit/test_agent_graph.py`,
  `tests/unit/test_deep_plan.py`

**Interfaces:**
- Consumes: the kinds of Task 2. `PLAN_ANALYSES` and `deep_plan.KINDS` follow `StatsKind` already.

- [ ] **Step 1: Write the failing tests.**

```python
def test_a_comparison_directive_asks_for_rows_not_averages():
    directive = analysis_directive("compare_groups")
    assert "'compare_groups'" in directive and "one row per" in directive
    assert directive != KIND_DIRECTIVE.format(kind="compare_groups")


def test_every_kind_is_explained_to_both_planners():
    for kind in ANALYZE_KINDS:
        assert kind in ANALYSIS_FIELD and f'"{kind}"' in deep_plan.SYSTEM_PROMPT


def test_a_plan_can_name_a_comparison():
    ...  # graph test: the plan names compare_groups, and the
    # loop's next request holds the directive
```

- [ ] **Step 2: Run** the three files. Expected: FAIL.
- [ ] **Step 3: Implement.** Exact copy:
  - **`ANALYSIS_FIELD`**, before "or none": "compare_groups (whether a difference between groups is
    real or chance, a significance test), distribution (the shape of one column: skewness, whether
    it is normal)".
  - **`ANALYSIS_GUIDE`**, after the balance sentence: "For whether a difference between groups is
    real or could be chance, use 'compare_groups'; for the shape of a column, 'distribution'. Which
    group is higher, without asking whether it is real, is a ranking for run_sql."
  - **`COMPARE_DIRECTIVE`:** "This question asks whether groups really differ: call analyze with
    kind 'compare_groups' and a query that returns one row per thing compared (an order, a customer,
    a day), with x its group and y its number. Do not average in the query. Give test only when the
    question names one. Answer with the numbers it returns, the size of the difference first. Do
    not compute a test in run_sql."
  - **`DISTRIBUTION_DIRECTIVE`:** "This question asks about the shape of a column: call analyze with
    kind 'distribution' and a query that returns y, one row per value. Give test only when the
    question names one. Answer with the numbers it returns. Do not compute a test in run_sql: the
    database has no test functions."
  - **`deep_plan.SYSTEM_PROMPT`**, in the list of kinds: `"compare_groups" (whether groups really
    differ), "distribution" (the shape of one column)`.
- [ ] **Step 4: Run** `uv run pytest -q`. Expected: PASS, with `REQUESTS_WITHOUT_ANALYSIS`
  unchanged. If a manifest test pins the prompt hash with analysis on, update that hash only.

### Task 4: The web card

**Files:**
- Modify: `web/src/api.ts` (`AnalysisKind`), `web/src/analysis.ts` (`NOTE_CODES`,
  `analysisHeadline`), `web/src/i18n/en.ts`, `web/src/i18n/vi.ts`
- Test: `web/src/analysis.test.ts`

**Interfaces:**
- Consumes: the summary keys and note codes of Task 1.
- Produces in `analysis.ts`: `pLabel(value: unknown, m: Messages): string`, and
  `formatMeasure(value: unknown, m: Messages): string` (2 decimals from 1 upwards, 4 significant
  digits below).

- [ ] **Step 1: Write the failing tests.**

| Case | English | Vietnamese |
|---|---|---|
| 2 groups, significant | `amount: weekend averages 12% more than weekday. This is unlikely to be chance (p = 0.0031).` | `amount: weekend trung bình cao hơn weekday 12%. Khó có khả năng là ngẫu nhiên (p = 0,0031).` |
| 2 groups, `difference_percent` null, difference 0.0042 | `amount: weekend averages 0.0042 more than weekday. …` | `amount: weekend trung bình cao hơn weekday 0,0042. …` |
| 3 groups, significant | `amount differs between 3 groups: highest in A, lowest in B. This is unlikely to be chance (p < 0.0001).` | `amount khác nhau giữa 3 nhóm: cao nhất ở A, thấp nhất ở B. Khó có khả năng là ngẫu nhiên (p < 0,0001).` |
| Not significant | `The data does not show a real difference in amount between 3 groups (p = 0.41).` | `Dữ liệu chưa cho thấy khác biệt thật về amount giữa 3 nhóm (p = 0,41).` |
| Skewed, not normal | `amount is right-skewed and not normally distributed (10,234 values).` | `amount lệch phải và không theo phân phối chuẩn (10.234 giá trị).` |
| Symmetric, normal | `amount is symmetric and fits a normal distribution (24 values).` | `amount đối xứng và phù hợp với phân phối chuẩn (24 giá trị).` |

  - `pLabel(0, en)` is `p < 0.0001`; `pLabel(0.0199, vi)` is `p = 0,0199`.
  - The 7 new note codes join `NOTE_CODES`. The existing test then demands both languages; extend
    its params with `test`, `p_value`, `default_test`, and `default_p_value`.
- [ ] **Step 2: Run** `cd web && npx vitest run src/analysis.test.ts`. Expected: FAIL.
- [ ] **Step 3: Implement.** Notes, in English and Vietnamese:

| Code | English | Vietnamese |
|---|---|---|
| `default_disagrees` | `The test asked for (${test}) and the default (${default_test}) disagree: p = ${p_value} against p = ${default_p_value}. Read the result with care.` | `Phép thử được yêu cầu (${test}) và phép mặc định (${default_test}) cho kết luận khác nhau: p = ${p_value} so với p = ${default_p_value}. Hãy thận trọng với kết quả này.` |
| `welch_undefined` | `One group never varies, so a classical ANOVA was used.` | `Có một nhóm không hề biến thiên, nên dùng ANOVA cổ điển.` |
| `small_groups` | `${count} groups have fewer than 30 rows, so the p-value is less reliable.` | `${count} nhóm có dưới 30 dòng, nên p-value kém tin cậy hơn.` |
| `large_sample` | `With ${rows} values, the p-value is approximate; look at the shape too.` | `Với ${rows} giá trị, p-value chỉ là gần đúng; hãy xem cả hình dạng phân phối.` |
| `ks_estimated` | `The mean and spread came from the same data, so this p-value is too high.` | `Trung bình và độ lệch lấy từ chính dữ liệu này, nên p-value bị cao hơn thực tế.` |
| `missing_groups` | `${count} rows have no ${column}; they are left out.` | `${count} dòng không có ${column}; đã bỏ qua.` |
| `single_row_groups` | `${count} groups have only one row and are left out.` | `Bỏ ${count} nhóm chỉ có một dòng.` |

  `methods` texts:
  - `compare_groups`: "Compares the group averages with a test that does not assume equal spread
    (Welch), unless the question names another." / "So sánh trung bình các nhóm bằng phép thử không
    giả định độ phân tán bằng nhau (Welch), trừ khi câu hỏi nêu phép khác."
  - `distribution`: "Skewness and kurtosis over every value, with a normality test (Shapiro-Wilk
    unless the question names another)." / "Độ lệch và độ nhọn trên mọi giá trị, kèm kiểm định phân
    phối chuẩn (Shapiro-Wilk, trừ khi câu hỏi nêu phép khác)."
- [ ] **Step 4: Run** `cd web && npm test && npm run typecheck`. Expected: PASS.

### Task 5: Questions for the analysis eval

**Files:**
- Modify: `eval/analysis/generate.py`, `eval/analysis/score.py`, `eval/analysis/run.py`
  (`CRITERIA`), `eval/analysis/questions.jsonl` (generated), `eval/analysis/README.md`
- Test: `tests/unit/test_analysis_eval.py`

**Interfaces:**
- Produces: check type `{"type": "summary", "field": str, "value": Any}`, which passes when the
  analysis summary's field equals the value.

- [ ] **Step 1: Write the failing tests.** The question set now has 21 questions with 7 controls and
  both new kinds. `test_a_summary_check_compares_one_field` covers a match, a mismatch, and no
  analysis. `shop/orders.csv` must stay byte-identical: compare its sha256 before and after.
- [ ] **Step 2: Run** `uv run pytest tests/unit/test_analysis_eval.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** The generator reads each expected value from `run_stats`, as it does for
  `trend`, and raises if it is not the one below:

| Id | Question | Kind | Expected |
|---|---|---|---|
| `compare-category` | Giá trị đơn hoàn thành của nhóm Đồ ăn và nhóm Đồ uống khác nhau thật hay chỉ do ngẫu nhiên? | `compare_groups` | `significant` true, `highest` "Đồ ăn" |
| `compare-weekend` | Is the average completed order really larger on weekends than on weekdays, or could it be chance? | `compare_groups` | `significant` false |
| `compare-anova` | Dùng ANOVA một chiều, kiểm tra giá trị đơn hoàn thành có khác nhau giữa các chi nhánh không. | `compare_groups` | `test` "anova", `significant` false |
| `shape-amount` | Giá trị đơn hoàn thành có theo phân phối chuẩn không, hay bị lệch? | `distribution` | `normal` false, `shape` "right-skewed" |
| `control-category` | Nhóm hàng nào có giá trị trung bình mỗi đơn hoàn thành cao nhất? | `none` | answer contains "Đồ ăn" |

  `CRITERIA` becomes `{"kind_right": 11, "correct": 10, "controls_without_analysis": 6}`: the old
  ratios over 14 analysis questions and 7 controls.
- [ ] **Step 4: Regenerate and run.** `uv run python -m eval.analysis.generate`, then the tests of
  Step 2. Expected: PASS, and `git diff --stat eval/analysis/questions.jsonl` shows 5 added lines.

### Task 6: Documents and the full check

**Files:**
- Create: `docs/adr/0065-statistical-tests.md`, `docs/learning/38-kiem-dinh-thong-ke.md` (Vietnamese)
- Modify: `docs/adr/README.md`, `docs/learning/README.md`, `docs/architecture.md` (the `analyze`
  section), `docs/progress.md`

- [ ] **Step 1: Write the ADR.** Decision, consequences, and the rejected options A and C from the
  spec; `welch_undefined`; and that real runs are pending.
- [ ] **Step 2: Write note 38.** Why Welch is the default, why size comes before the p-value, why a
  named test runs next to the default, and how checking labels at $0 found a doubtful one.
- [ ] **Step 3: Update progress.md.** Correct its "not pushed" line: `origin/main` is at `e3b65dd`.
  Keep the file under 60 lines.
- [ ] **Step 4: Run everything.** `uv run pytest`, `uv run ruff check .`,
  `uv run ruff format --check .`, `uv run pyright`, and `cd web && npm test && npm run build`.
  Expected: all pass, and pyright reports 0 errors in `src`, `eval`, `sandbox`, and `scripts`.
- [ ] **Step 5: Ask for a review** of the whole change, then fix what it finds. The spend starts
  only after this, so that the paid runs measure the final code.

### Task 7: Paid runs, each after the user's yes

Build the image from the reviewed code first:
`docker build -f sandbox/Dockerfile -t da-agent-sandbox:tests .`. All runs use `--image
da-agent-sandbox:tests` and `--routes groq:openai/gpt-oss-20b`.

- [ ] **Step 1: Analysis eval, about $0.06.**

```bash
uv run --env-file .env python -m eval.analysis.run --routes groq:openai/gpt-oss-20b \
    --output-dir eval/reports/analysis-tests --attempts 3 --image da-agent-sandbox:tests
```

  - **Pass:** the original 16 questions lose at most 1 against 2026-11-26 (right kind 8 of 10 in
    every attempt; correct 6, 8, and 7 of 10), and the new questions meet the criteria.
  - The default `--max-total-tokens` is 600,000. If the runner stops on it, report that and ask
    before raising it.
  - **Fail:** fix the prompt text and ask before running again. Do not go on to DABench.
- [ ] **Step 2: DABench dev, about $0.14.** Datasets: `eval/reports/locale/dab-new/datasets`, the
  final column-locale build.

```bash
uv run --env-file .env python -m eval.dabench.run --set dev --agent graph --analysis \
    --routes groq:openai/gpt-oss-20b --datasets-dir eval/reports/locale/dab-new/datasets \
    --output-dir eval/reports/dabench/run-3-dev --max-total-tokens 20000000 --workers 2 \
    --image da-agent-sandbox:tests --record
uv run --env-file .env python -m eval.dabench.reformat --run-dir eval/reports/dabench/run-3-dev \
    --routes groq:openai/gpt-oss-20b
uv run python -m eval.dabench.score --run-dir eval/reports/dabench/run-3-dev
```

  - **Read it question by question** against `run-2-dev/dev_details.jsonl`: gained, lost, and
    whether each change used a new kind.
  - **Pass:** at least 8 of the 13 reachable questions are right. The baseline under this build is
    about 67, not 69.
- [ ] **Step 3: DABench test, about $0.18, only if dev passed.** The same commands with `--set test
  --include-test` and `run-3-test`. Read `score.json` only, as aggregates. Report it as the third
  run on test.
- [ ] **Step 4: Record the results** in `docs/eval/README.md`, the ADR, and `docs/progress.md`: the
  counts, the intervals, the cost of each run, and that each is one run.
