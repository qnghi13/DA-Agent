# 0061: Insight cards from model-named roles and code-computed analyses

**Status:** Accepted, 2026-12-01. Extends [0051](0051-fixed-analyses.md) and
[0057](0057-status-groups.md). Design: [insight cards](../design/2026-12-01-insight-cards.md).

**Context:** People who do not work with data often do not know what to ask, and the agent answers
only when asked. Quick-insight features compute fixed analyses and rank the results:

- Power BI Quick Insights;
- top-k insight extraction (SIGMOD 2017);
- Tableau Pulse, which first needs a metric definition.

All of them must know which column is the metric before they scan. The user wants the cards
right after the upload.

**Decision:**
- **Roles, named once by a model.** After status groups, one model call names a table, its date,
  the measure the owner watches with a short label, up to 4 text columns to split by, and the status
  groups that count with the group column they apply to. When a table has one group column, code
  fills it in; with two, such as payment and order states, the model must name it.
  - Code lists the candidates: tables with a date, a number column, and at least 30 rows.
  - Code checks every name and type against the build.
  - Problems go back as feedback, and an empty reply is asked again, within 3 attempts.
  - The roles go into `DatasetSpec.insight_roles`. Only this step or the user sets them, never a
    spec proposal.
  - Rebuilds keep roles that still fit the build and drop the others.
- **Cards, computed by code after the build is installed.** The ingest and build jobs write the
  SQL from the roles (names quoted, the counted groups as a filter) and run the fixed analyses in
  the sandbox:

  | Card | Analysis | Shown when |
  |---|---|---|
  | Change | the last whole month against the one before, split by the dimensions (`explain_change`), reading only those two months | both totals are above 0 and it changed by at least 10% |
  | Trend | the last 12 whole months, at least 6 (`trend`) | the slope is significant |
  | Unusual days | daily totals over the last 365 days (`outliers`) | 1 to 5 days have \|z\| of at least 6 |

  Cards are ordered by score, and stored in `summary["insights"]` with the findings left out and
  why. The scores are not on one scale: a change scores its percent, a trend 50, and unusual days
  30 plus their count, so a change under 30% shows after the others. Any failure leaves no cards and
  never fails the dataset.
- **Web.** The conversation's empty state shows the cards above the suggested questions:
  - the headline comes from the existing analysis headlines;
  - one detail line;
  - a button that puts a follow-up question into the composer;
  - wording in both languages, from code templates.

**Consequences:**
- **On the synthetic shop, with roles written by hand and no model call:**
  - the cards found the October drop led by branch Q1 and the planted spike on 2026-02-21;
  - no card was wrong;
  - no trend card appeared, because the planted growth is in one category only and v1 scans only
    the total.
- **The |z| of at least 6 rule was set after seeing this shop.** Its seasonal Decembers (z 3.5 to
  5) pushed the outlier count to 6, and the first rule (1 to 5 outliers at the method's 3.5) then
  dropped the real spike (z 20).
- **Cost:** one model call per upload with candidates, inside the upload's budget. About 3 sandbox
  runs are added to the ingest or build job.
- **Spec fields.** `InsightRoles` is part of the spec the sandbox validates, so the sandbox image
  must be rebuilt with the code, as for any spec field.
- **Not yet measured:** the roles step with a real model. Running it on the synthetic shop and the
  24 dev builds costs about $0.10, and the user approves it first.
- **Known gaps:**
  - no cards after adding files (ADR 0045);
  - roles can be edited only through the spec, and renaming a role's column in the review drops
    the roles and the cards;
  - no debt or stock cards;
  - one measure only;
  - a change card needs at least one dimension.

**Rejected:**
- **Code guessing roles from column types:** it can sum a unit price or count cancelled orders, and
  show the result confidently.
- **A model writing questions for the agent to answer:** 5 agent runs per upload, and the findings
  are not ranked by the data.
- **The model writing card text:** numbers and words both come from code, so nothing on a card is
  invented.
