# 0065: Statistical tests: a safe default, and the test the question names

**Status:** Accepted, 2026-12-26. Extends [0051](0051-fixed-analyses.md). Design:
[statistical tests](../design/2026-12-26-statistical-tests.md).

**Context:** DuckDB SQL has no test functions, so the agent could not say whether a difference
between groups is real or what shape a column has. This was the largest group of misses on the dev
questions of InfiAgent-DABench: 14 of 49 (run 2, 2026-12-26). It tried calls such as
`shapiro_wilk()` and gave up. The choice of test matters: on one dev question, classical ANOVA and
Welch's ANOVA fall on opposite sides of 0.05.

**Decision:**
- **Two kinds in `analyze`, and one new argument, `test`.**
  - `compare_groups`: `x` is the group, `y` the number, one row per thing compared.
  - `distribution`: the centre, spread, skewness, kurtosis, and normality of `y`.
- **Code picks the test unless the question names one.**
  - The defaults are Welch's t-test, Welch's ANOVA for 3 or more groups, and Shapiro-Wilk.
  - The model fills `test` only when the question names a test. Blank and "auto" mean the default.
- **The default always runs too.** When it and the named test fall on opposite sides of 0.05, the
  summary holds both p-values and a note tells the user. This is the guard against a wrongly
  filled `test`.
- **The size comes with the p-value.** Two groups get the difference, its percentage, and a 95%
  Welch interval. More groups get the highest, the lowest, and the difference between them.
- **Rank tests are worded by ranks.** For Mann-Whitney and Kruskal-Wallis, the result names the group
  that tends to be higher and gives medians, never averages. A few very large orders can put the
  averages the other way round, and a note says so when they do.
- **Dates and durations are refused as `y`** in every kind, with the fix (`date_diff`). Read as
  numbers they are nanoseconds, and a missing one became the smallest integer.
- **Past 1 million rows,** these two kinds ask for a repeatable random sample, not for averages.
- **Refusals.** One row per group (the query was averaged), more than 50 groups, no variation, and
  fewer than 8 values for a distribution.
- **A constant group among 3 or more** (a channel with no cancelled order) leaves Welch's ANOVA
  without a result, so Brown-Forsythe's ANOVA runs, with a note. The approved design said classical
  ANOVA. The review showed why not: in a simulation with equal means, unequal spread, and one tiny
  constant group, classical ANOVA found a difference in 48% of 2,000 runs and Brown-Forsythe in 5%.
- **Constants an answer cites are in the summary** (`alpha`, `p_below`, `confidence_percent`),
  because tracing rejects a number that no result holds.
- **Wording is fixed by code.** The web never says that groups are the same, only that the data does
  not show a difference. The model gets the same guidance with each result.

**Consequences:**
- **Checked at $0:** scipy agrees with 13 of the 14 dev labels. The other label calls a column
  normal when every test rejects it.
- **No new dependency.** scipy and statsmodels were already in the image. A million values are
  described inside the 512 MB limit (Docker test).
- **scipy 1.18.1:** `kstest(values, "norm", args=...)` raises a `TypeError`, so the values are
  standardized first.
- **Known gaps:**
  - Repeated rows are not caught. The fan-out check looks for a SUM, AVG, or COUNT over a join, and
    these queries have none, so an order repeated for each of its lines counts more than once and
    makes the p-value too small. `correlation` has the same gap.
  - A named classical ANOVA or Student's t-test is as unsafe with unequal spread as anywhere. The
    disagreement note is the only warning.
  - The card does not say which test ran, unless the two disagree.
  - Paired tests, chi-square, and which pair of groups differs are not covered.
- **Measured on the synthetic shop** (2026-12-26, [results](../eval/README.md)): the agent picks the
  new kinds (12 of 12 calls), and no control question called an analysis (0 of 33). A first run
  missed its bar on correct answers, partly because the model sent `welch` for a named ANOVA. The
  prompt was fixed and the named test then ran 3 of 3 times. The full set was not rerun.
- **Measured on DABench dev:** 7 of the 13 reachable questions (bar 8: not passed), none before. In 5
  of the 6 misses the test result was right and the answer was lost afterwards, mostly because it has
  several parts. The test split was not run.
- **Not covered:** a two-sample Kolmogorov-Smirnov test. A plan that needs one picks
  `compare_groups` and then finds no such test.

**Rejected:**
- **Always Welch:** simplest, but ignores a test the user names.
- **Every test returned, and the model chooses:** a small model can pick the convenient p-value.
- **Free-form Python:** rejected in ADR 0051, for reasons that still hold.
