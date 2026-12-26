# Statistical tests: is a difference real, and what shape is a column

**Status:** approved (2026-12-26), not built. Plan: [2026-12-26-statistical-tests-plan.md](2026-12-26-statistical-tests-plan.md). Extends [ADR 0051](../adr/0051-fixed-analyses.md).

## Why

People ask whether a difference is real ("do weekend orders spend more, or is that chance?") and
what a column looks like ("is this normally distributed, or skewed?"). DuckDB SQL has no test
functions, so the agent tries calls such as `shapiro_wilk()`, fails, and gives up or runs out of
turns.

On the 118 dev questions of InfiAgent-DABench (run 2, 2026-12-26), 49 were missed. A quick
classification from the question, the label, and the last query found this to be the largest group:

| Missing method | Dev misses |
|---|---|
| Normality test | 12 |
| Comparison of group means | 2 |

**Checked before this design ($0).** scipy and statsmodels were run on the built dev datasets for
these 14 questions. They agree with 13 labels. The other label says a column is normal when every
test rejects it, so it looks wrong. The ceiling on dev is therefore 69 + 13 = 82 of 118, and the
real gain will be lower, because the model still has to call the tool and format the answer.

The benchmark asks for normality more than users do. Group comparison gets the same weight here
because users need it more.

## Prior art

- **Welch by default.** [Delacre, Lakens, and Leys (2017)](https://doaj.org/article/0281c8775a014ae2a55e7f89b78969af)
  recommend Welch's t-test as the default, and advise against choosing a test from a preliminary
  test of equal variances.
- **Automatic test selection in R.** [gtstats](https://cran.r-project.org/web/packages/gtstats/vignettes/inferential-tests.html)
  uses Welch's t-test and Welch's ANOVA by default, reports an effect size separately, and
  documents its rule so that a user can audit it. `visStatistics` also reports an effect size with
  the chosen test.
- **Shapiro-Wilk on large data.** The [scipy documentation](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.shapiro.html)
  says the p-value may not be accurate above 5,000 rows.
- **Not found.** One search returned nothing about how Tableau, JMP, or jamovi choose a test, so
  this design claims nothing about them.

## Goals, non-goals, anti-goals

**Goals**

- One `analyze` call answers "is the difference between these groups real?" for two or more
  groups, and "what is the distribution of this column?".
- The size of a difference comes before its p-value. With 100,000 orders, a trivial difference is
  significant.
- A test the user names is the test that runs.

**Non-goals**

- Paired or one-sided tests, chi-square, and which pair of groups differs after an ANOVA.
- Regression and machine learning.
- New charts, a histogram included, and new buttons in the web.
- Insight cards (ADR 0061) do not use the new kinds.

**Anti-goals**

- The model shopping for the p-value it likes.
- "Not significant" reported as "the groups are the same".

## Approaches

| | Approach | Trade-off |
|---|---|---|
| A | Code always runs Welch | Simplest and safest, but ignores a test the user names |
| **B (chosen by the user)** | Welch by default; a named test when the question names one; code warns when the two disagree | Follows the user; one more argument the model can fill wrongly |
| C | Return every test and let the model choose | Flexible, but a small model can pick the convenient p-value |

Why this matters: on one dev question, the classical ANOVA the question names and Welch's ANOVA
fall on opposite sides of 0.05.

The new work goes into `analyze` as two kinds, not into a new tool. Arguments, sandbox, evidence
records, number tracing, and the plan's required field then work as they do today.

## Design

### Arguments

`analyze(kind, sql, x, y, test?)`:

| Argument | `compare_groups` | `distribution` |
|---|---|---|
| `sql` | One row per thing compared: an order, a customer, a day | One row per value |
| `x` | The group column | Not used; repeats `y` |
| `y` | The numeric column to compare | The numeric column to describe |
| `test` | `welch` (default), `student`, `anova`, `mann_whitney`, `kruskal` | `shapiro` (default), `ks`, `dagostino` |

- `test` is filled only when the question names a test. Its description says so.
- "t-test" without more detail is `welch`. "One-way ANOVA" is `anova`.
- A 0/1 `y` works, so "is the cancel rate different between channels?" is a comparison of means.

**Checked in the Worker (`parse_analyze`):** `test` belongs to its kind, and no other kind accepts
`test`. For `distribution`, a missing `x` becomes `y`. Each message tells the model the fix.

### `compare_groups`

1. **Rows left out, each with a note:** rows with no group, rows with no numeric `y`, and groups
   with fewer than 2 rows.
2. **Refusals:**
   - Fewer than 2 groups remain. When every group has one row, the message says the query looks
     aggregated and must return one row per order, customer, or day.
   - More than 50 groups.
   - No group has any variation in `y`.
   - `student` or `mann_whitney` with more than 2 groups; the message names `anova` or `kruskal`.
3. **The default test.** `welch` is Welch's t-test for 2 groups and Welch's ANOVA for 3 or more.
   All tests are two-sided, at 0.05.
4. **The size:**
   - **Rank tests** (added after the review): the groups with the highest and lowest mean rank and
     their medians, with no difference of means.
   - **2 groups:** the difference in means (highest minus lowest), that difference as a percentage
     of the lower mean when it is above 0, and its 95% Welch interval for any test on means.
   - **3 or more:** the highest and lowest groups, and the difference between their means.
5. **Table:** `[x, rows, mean, median, std]`, one row per group, highest mean first. `std` is the
   sample standard deviation.
6. **Summary:** `method`, `test`, `statistic`, `p_value`, `significant`, `groups`, `rows`, and the
   size fields.

### `distribution`

1. **Refusals:** fewer than 8 values (D'Agostino needs 8, and one rule is easier to explain), or a
   constant column.
2. **Summary:** `rows`, `mean`, `median`, `std` (sample), `min`, `p25`, `p75`, `max`, `skewness`,
   `kurtosis`, `shape`, `method`, `test`, `statistic`, `p_value`, `normal`.
   - Skewness and excess kurtosis use scipy's defaults: population formulas, and 0 for a normal
     distribution. `method` states this.
   - `shape` comes from code: `symmetric` for |skewness| below 0.5, else `right-skewed` or
     `left-skewed`.
   - `normal` is `p_value >= 0.05`.
3. **`ks`** compares with a normal distribution that has the column's own mean and standard
   deviation. That makes its p-value too high, so a note says so.
4. **Table:** none.

### Notes

| Code | When |
|---|---|
| `default_disagrees` | A named test and the default fall on opposite sides of 0.05. Gives both p-values |
| `welch_undefined` | One of 3 or more groups never varies. Welch's ANOVA has no result then, so Brown-Forsythe's runs (changed after the review, ADR 0065) |
| `means_differ` | A rank test ran, and the averages point to another group than the ranks |
| `small_groups` | A group has fewer than 30 rows, so its shape affects the p-value |
| `large_sample` | `shapiro` ran on more than 5,000 values, so its p-value may not be accurate |
| `ks_estimated` | `ks` ran |
| `missing_groups`, `single_row_groups`, `rows_without_value` | Rows were left out, with counts |

When the two disagree, the summary also holds `default_test` and `default_p_value`, because number
tracing reads the summary and not the notes.

`default_disagrees` is the guard against a wrongly filled `test`. The default always runs too, the
model reads the note, and the web card shows it to the user.

### Rounding

`rounded` keeps 2 decimals, which turns a mean of 0.0031 into 0. The new kinds keep 2 decimals from
1 upwards and 4 significant digits below it. Statistics, p-values, skewness, and kurtosis keep 4
decimals. A `p_value` of 0.0 means below 0.00005, and the guidance tells the model to write
"below 0.0001".

### What the model is told

- **Plan field and guide.** One phrase per kind:
  - `compare_groups`: whether a difference between groups is real or chance.
  - `distribution`: the shape of a column, such as skewness or normality.
  - A plain "which is higher" stays a ranking with `run_sql`.
- **Directive for `compare_groups`.** It asks for one row per thing compared, not averages. This is
  the opposite of the tool's general advice to aggregate first, so that sentence gains the
  exception.
- **Guidance in the result**, as `explain_change` has:
  - Give the size of the difference before the p-value.
  - Significant means unlikely to be chance. It does not mean large, and it does not say why.
  - Not significant means the data does not show a difference. It does not mean the groups are
    equal.
- **Deep analysis.** Its planner prompt lists the kinds by hand, so it gains both.
- All of this is sent only when `analyze` is offered. Runs without it keep their bytes, and the
  pinned hash test stays green.

### Web

The existing card gets a headline per kind and the note texts, in both languages. No chart.

> Weekend orders are 12% higher than weekday orders. This is unlikely to be chance (p = 0.003).

> The data does not show a real difference in amount between 3 branches (p = 0.41).

> amount is right-skewed and not normally distributed (10,234 values).

### Code

| Part | Change |
|---|---|
| `storage/hypothesis.py` (new) | Both analyses. `stats.py` is already long |
| `storage/stats.py`, `sandbox/da_sandbox/__main__.py` | Two kinds, dispatch, and `test` passed through |
| `sandbox/Dockerfile` | Copies the new module. ADR 0060's Docker test caught this omission |
| `runner/runner.py` | `StatsKind` and `StatsRun.test` |
| `storage/sandbox_dataset.py`, `agent/tools.py` | Pass `test`; add the guidance |
| `agent/analysis.py`, `planning.py`, `deep_plan.py` | Arguments, checks, and prompt text |
| `web/src/analysis.ts`, `api.ts`, `i18n/` | Kinds, headlines, notes |

- **No new dependency.** scipy and statsmodels are already in the sandbox image.
- **scipy 1.18.1:** `kstest(values, "norm", args=(mean, sd))` raises a `TypeError`. Standardize the
  values and call `kstest(z, "norm")`.
- **Speed.** On 1 million rows, each test took under 0.3 s, and one process that ran most of them
  peaked at 206 MB. This was outside the sandbox and without the DuckDB query.

## Measuring

**Free**

- Unit tests against known values for each test, each refusal, each note, and rounding of small
  values.
- Argument tests, the pinned hash with analysis off, and a Docker test for both kinds.
- The synthetic shop in `eval/analysis/` gains questions, without changing the bytes of its data:
  - a real difference, a comparison with no planted difference, a named test, and a distribution;
  - a control such as "which branch has the highest average order?", which must run no analysis.

**Paid: ask before each run**

| Run | Estimate | Basis |
|---|---|---|
| Analysis eval, 3 attempts | about $0.06 | $0.042 for 16 questions before |
| DABench dev | about $0.14 | $0.134 in run 2 |
| DABench test, once, aggregates only | about $0.18 | $0.173 in run 2 |

- **Before the DABench runs**, dev is compared with run 2 question by question. Two changes would
  mix in: the final column-locale build, which likely lowers dev by 2, and one run's noise.
- **What counts as success:**
  - at least 8 of the 13 reachable dev questions become right;
  - the existing questions of the analysis eval do not lose more than 1, because two more kinds in
    the plan field may draw calls away from the others.
- **Test** runs only if dev succeeds. It will be the third run on test, and is reported as such.

## Builder check (self, no subagent)

Calls made while reading this as the builder:

- **Aggregated input.** Code refuses groups with one row, not every `GROUP BY`. Daily revenue on
  weekdays against weekends is a valid comparison whose rows are days.
- **Two groups with `anova`** runs as asked; it equals Student's t-test.
- **What `default_disagrees` compares.** For `mann_whitney` and `kruskal` it still compares with
  Welch, although rank tests ask a slightly different question. The note states both results
  without calling either one wrong.
- **Coverage.** `_coverage` still runs on `x`. The new kinds ignore the dates it returns.
- **Checkpoints.** No graph state changes. A stored run without `test` reads as before.

## Left to the builder

- Wording of messages, notes, and headlines.
- Pandas details.
- Which synthetic columns the new eval questions use.
