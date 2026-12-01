# Insight cards: what stands out, shown as soon as the data is ready

**Status:** approved (2026-12-01) and built; [ADR 0061](../adr/0061-insight-cards.md), plan in
[2026-12-01-insight-cards-plan.md](2026-12-01-insight-cards-plan.md). Approach A approved by the user. Project C of B, C, D
([analysis tools](2026-11-26-analysis-tools.md)).

## Why

People who do not work with data often do not know what to ask. The agent answers only when asked.
Insight cards show a few findings the moment a dataset is ready, without a question:

- "Revenue in October fell 12% from September, mostly at branch Q1."
- "Revenue is rising, about 1.2 million a month."
- "One unusual day in the last 12 months: 21/02."

Each card offers a question to ask next.

**When (user, 2026-12-01):** right after the upload, so the cards are ready when the dataset is.

## Prior art

- **Power BI Quick Insights** runs a fixed set of algorithms over a dataset (change, trend,
  outliers, majority, and others) and ranks the results.
- **"Extracting Top-K Insights from Multi-dimensional Data"** (Tang et al., SIGMOD 2017) scores each
  finding by impact times statistical significance.
- **Tableau Pulse** asks the user to define a metric first, then finds insights about it.
- **The common thread:** knowing which column is the metric comes before any scan, and statistics
  are computed, not written by a model. This project reuses the fixed analyses of ADR 0051.

## Goals, non-goals, anti-goals

**Goals:**
- **When cards appear:** at most 3 cards when a dataset becomes ready, in the conversation's empty
  state above the suggested questions, in the UI language.
- **What fills a card:** every number comes from code. The model only names the roles of columns,
  once per spec.
- **Following up:** a card's button puts a follow-up question into the composer.
- **No harm on failure:** a failure anywhere leaves the dataset without cards, never failed.

**Non-goals in this version:**
- Debt or stock cards: these need the right pair of tables, the risk ruled out in ADR 0060.
- Shares by segment.
- Correlations.
- More than one measure.
- Editing roles in the web: they show in the spec, and a user can change them through the spec as
  for status groups.
- Cards after adding files (ADR 0045). An applied version shows no cards rather than stale ones.

**Anti-goals:**
- **A confident card about a wrong sum,** such as a sum of unit prices or a total with cancelled
  orders. That is why a model, not a column-type guess, picks the measure and the counted groups.
- **Many weak cards.** A finding that is not clear enough is left out.

## Approaches

| | Approach | Trade-off |
|---|---|---|
| **A (chosen)** | A model step labels column roles once; code scans with the fixed analyses and ranks | One small call per upload; every number from code; a wrong role is visible in the spec |
| B | Code guesses roles from column types | No call; can sum a unit price or count cancelled orders and show it confidently |
| C | A model writes 5 questions and the agent answers each | Most flexible; 5 agent runs per upload, slow and costly; findings not ranked by the data |

## Design

### 1. Roles: a model step after the build (`da_agent.ingestion.insight_roles`)

The step follows the shape of status groups (ADR 0057). It runs after them in
`prepare_dataset`, on the final build report, and only when the spec has no roles yet.

**Candidates.** Code lists the tables that have a date or datetime column, at least one number
column (money, quantity, integer, number), and at least 30 rows. For each column it shows:
- name and type;
- for text columns, the listed values (up to 12) or the distinct count;
- for number columns, the mean;
- the table's row description and row count.

At most 10 tables, largest first.

**One call.** The prompt asks for the measure the owner watches most: the money or quantity the
shop sells, summed over rows. It says what is not a measure: unit prices, ids, balances, and
running totals. Fields:

- `table`;
- `date`: the date each row belongs to, such as the order date;
- `measure`: `{column, label}`, where `label` is a short name in the dataset's language, such as
  "doanh thu";
- `dimensions`: up to 4 text columns to split by, such as branch, channel, or category;
- `counted`: the status labels that count. It is used only when the table has a status group
  column, for example `["completed", "in_progress"]`.

The documents the user gave are included, as for status groups. A reply of `{"none": reason}` is
allowed.

**Code checks.**
- The table and columns exist.
- `date` is a date or datetime column.
- `measure` is a number column.
- The dimensions are text columns, at most 4 of them, and not the measure or the date.
- `counted` uses the fixed labels, and only when a group column exists.
- `label` has 1 to 40 characters.

Problems go back as feedback and an empty reply is asked again, within 3 attempts in all. Any
failure means no roles.

**Stored in the spec.** `DatasetSpec.insight_roles: InsightRoles | None`. It is set by this step or
by the user, never by a spec proposal. Rebuilds of an approved spec reuse it without a call. A
spec whose roles name a column that no longer exists keeps the build and drops the roles.

### 2. Cards: computed by the Worker after the build is installed (`da_agent.worker.insights`)

The ingest and build jobs call `compute_cards(dataset, roles, report)` after `_install`, through
`SandboxDataset.stats`. Each call is a fresh sandbox, and the SQL passes the guard. They store the
result in `summary["insights"]`.

**Base query.** Code builds it with quoted identifiers:

```sql
SELECT CAST(date AS DATE) AS day, <dimensions>, SUM(measure) AS value
FROM table WHERE group_column IN (<counted>) GROUP BY ALL
```

There is no `WHERE` when nothing is counted. The data covers the date column's min to max, taken
from the build report.

**Candidate findings:**

| Kind | Analysis | Kept when | Score |
|---|---|---|---|
| `explain_change` | the last whole month against the month before, split by the dimensions | both totals above 0 and the change at least 10% | the absolute change % |
| `trend` | the monthly totals of the last 12 whole months (at least 6) | the direction is increasing or decreasing (p < 0.05, the existing method) | 50 |
| `outliers` | daily totals over the last 365 days of data (at least 30 days) | 1 to 5 days with \|z\| of at least 6 (set after the synthetic shop, see ADR 0061) | 30 + count |

- **Ranking:** a card is kept when it passes, and the kept cards are ordered by score, so there are
  at most 3.
- **Skips:** a finding that refuses or fails is skipped, and its reason is stored in the
  summary's `skipped` list.
- **Card fields:** each card holds `kind`, `arguments` (with `y` set to the measure label, so
  existing headlines read well), `summary`, `notes`, `table`, and `sql`.
- **Review changes (2026-12-01):** roles name the group column `counted` applies to (filled in
  when the table has only one). The change query reads only its two months, and needs both totals
  above 0. Query aliases start with `_`, so no clean column name can collide with them.
- **The `summary["insights"]` record:** it holds `{"cards": [...], "roles": {...}}`, or
  `{"cards": [], "reason": "..."}`.
- **Cost:** about 3 sandbox runs of about 2.75 s each, added to the job.

### 3. Web

**Where.** `EmptyState` in `Conversation.tsx` shows the cards above the suggested questions.

**What a card shows.**
- The headline comes from the existing `analysisHeadline`, so both languages and number formats
  already work.
- One line of detail: the top segment for a change, and the days for outliers.
- An "Ask about this" button that puts a question into the composer.

**Questions in both languages.**
- For a change: "Why did {label} change in {month}?" With analysis on, the existing explain_change
  path answers it.
- For a trend: "How has {label} moved month by month?"
- For outliers: "What happened on {day}?"

**When nothing shows.** No cards render when there are none.

### Trust and limits

- **Model input.** Cell values and documents are data in the roles prompt, framed as in the status
  step. The reply can only name columns that exist and labels from the fixed set.
- **Labels.** The label is free text shown in the web, escaped by React. It is also cut to 40
  characters.
- **SQL.** Code writes it from checked names, and it passes the guard. No model text becomes SQL.
- **Spend.** The roles call counts against the upload's budget.

### Measuring

**$0 checks.**
- Unit tests for candidates, reply checks, spec storage, SQL building, ranking, and the web card.
- One Docker test computes cards on a small dataset.

**The synthetic shop (`eval/analysis`).**
- `spec.json` gains hand-written roles and status groups.
- The build-only run then computes cards with no model call.
- The expected cards:
  - October against September, down, with Q1 leading the change;
  - the one planted unusual day inside the last 365 days, 2026-02-21;
  - a trend card if the series is significant.
- Report which planted effects were found and any card that is not one of them.

**Real calls (ask first).**
- The roles step on the synthetic shop and on the 24 dev builds: about $0.004 each, about $0.10 in
  all.
- Measured against hand labels written before the run (measure, date, counted), as for status
  groups.
- I read the cards of 5 dev shops by hand.

## Builder check (self, no subagent)

A reviewer read this design as the builder would, and settled these calls without the user. Each
is listed here so it can be checked.

- **A month is "whole"** when the data covers its first and last day, according to the build
  report's min and max of the date column.
- **The 10% and 6-month thresholds** are module constants.
- **Order of the steps:** roles run after status groups, because `counted` needs the group column.
- **The version path (adding files):** it writes `summary` through `_summary`, so it has no
  `insights` key. The web shows no cards, which matches the non-goal.

## Left to the builder

- The wording of the prompt, the cards, and the questions.
- The exact detail line.
- The test fakes.
