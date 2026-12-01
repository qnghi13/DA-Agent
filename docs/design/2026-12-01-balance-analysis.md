# Balance analysis: what remains at the end of a day

**Status:** approved (2026-12-01) and built; [ADR 0060](../adr/0060-balance-analysis.md), plan in
[2026-12-01-balance-analysis-plan.md](2026-12-01-balance-analysis-plan.md).

## Why

Shop owners ask what is still owed and what is still in stock: "how many customers still owe us at
the end of 12/11", "the 3 customers who owe the most", "debt by age 0–7, 8–15, over 15 days", "how
many boxes and loose tablets are left today", "the batch nearest to expiry that still has stock".
The answer is a **balance**: every movement up to the end of a day, added with its sign.

On the +76 `regression` run, 8 of the 12 questions of this kind were not correct:

- **6 abstained on the token budget.** The agent explored for 7 to 9 turns (payment tables,
  rewritten queries, batch tables) and ran out of tokens, about 60,000 per question.
- **2 were wrong.** One joined on the wrong id with a bound that dropped the last day. One counted
  from the wrong day.
- The dev shops hold 110 such questions (4.6%).

"Average purchase price" was in the same audit group, but it is a weighted mean, not a balance, so
it is left out here.

## Prior art

- **Stock and accounting systems keep balances as signed movements:**
  - Odoo stock moves and "inventory at date";
  - a journal's debit and credit lines;
  - QuickBooks and Xero receivables aging: the open amount of each invoice at a date, bucketed by
    days since the invoice date.
- **BI tools call these semi-additive measures:** Power BI `CLOSINGBALANCE*`, SSAS `LastNonEmpty`,
  and dbt MetricFlow cumulative metrics.
- **The pattern:** the movements carry the meaning; adding them up to a cut-off is fixed code.

## Goals, non-goals, anti-goals

**Goals**

- **One call instead of exploring.** One `analyze` call answers a balance question. The model
  writes one query of movements; code applies the day cut-off, adds per item, keeps open items,
  counts, ranks, and buckets by age.
- **Any dataset.** It works for debt, stock, batches, deposits, or prepaid credit.

**Non-goals**

- Choosing which movements count: COD, cancelled orders, or returns are the documents' rules and
  the model's choice.
- Splitting a balance into large and loose units (the model's arithmetic on the result).
- Weighted average prices.
- A build-time ledger (approach B).
- A chart.

**Anti-goals**

- A number that looks precise but silently mixes items: overpaid orders netted against unpaid
  ones, or movements after the day counted.

## Approaches

| | Approach | Trade-off |
|---|---|---|
| **A (chosen)** | `analyze` kind `balance`: the model gives signed movements, code computes as of a day | one call; code does cut-off, open items, aging; the model still picks the movements |
| B | build-time ledger detected by a model step | agent only filters; detecting pairs on any schema is hard and a wrong pair is silent |
| C | a recipe in the prompt and a larger budget | cheapest; every prompt changes and the exploring stays |

## Design

### Tool arguments

`analyze(kind="balance", sql, x, y, dimensions?, as_of, opened?, ages?)`:

| Argument | Meaning |
|---|---|
| `sql` | One SELECT, one row per movement. |
| `x` | The date or timestamp of the movement. |
| `y` | The signed amount: `+` raises the balance (an order's total, goods received), `-` lowers it (a payment, goods sold). |
| `dimensions` | 0 to 2 columns. The first is the **item** that holds a balance (an order, a product, a batch). The optional second is a **group** that items add up to (a customer, a supplier). With none, one balance. |
| `as_of` | An ISO date. The balance at the **end** of that day. |
| `opened` | Optional column: the date each item started (an order date), for its age. Needs an item. |
| `ages` | Optional increasing whole days, 1 to 5 of them, such as `[7, 15]`, for the groups 0–7, 8–15, and over 15. Needs `opened`. |

### What the Worker checks before the sandbox (`parse_analyze`)

- `as_of` is required and must be an ISO date.
- `dimensions` holds 0 to 2 names.
- `opened` needs at least one dimension.
- `ages` are whole days from 0 to 100,000 and strictly increasing, 1 to 5 of them, and need
  `opened`.

Each refusal message tells the model the fix.

### What code computes (`da_agent.storage.balance`, in the sandbox through `StatsRun`)

1. **Cut-off.** Rows whose `x` is on or before the end of `as_of` count, at any time of day:
   `x < as_of + 1 day`, compared on the date part.
   - Later rows are left out, with a note giving their count.
   - Rows with no `x` or no numeric `y` are left out with a note. So are rows with an empty
     item.
   - When no row is on or before `as_of`, the analysis refuses with a message naming the earliest
     date the query returns.
2. **Balance per item.** The sum of `y` per item. When there is no item, the whole query is one
   item.
3. **Open items.** Only items whose balance is above 0 count.
   - Items below 0 (overpaid, negative stock) are left out with a note: their count and sum.
   - Items at 0 are closed.
4. **Groups.** A group's balance is the sum of its open items.
   - Open items whose group is empty count in the total and in a group shown as null, with a note.
     An example is a walk-in customer's debt.
   - An item seen under two group values takes the value of its latest counted row, with a note.
5. **Age.** `as_of` minus the item's earliest `opened`, in days. An item opened on `as_of` is 0
   days old.
   - Open items are bucketed by `ages`.
   - Items without `opened` are counted in a note and left out of the buckets, but not out of the
     total.
6. **Rounding.** Amounts are rounded to 2 digits; whole numbers stay whole.

### Result

**Summary:**

- `as_of`, `total` (the sum of open balances), `open_items`;
- `groups` (open groups, when grouped);
- `left_out_later`, `negative_items`, `negative_total`;
- with ages, `ages`: a list of `{label, from_days, to_days, total, items}`;
- `method`: one sentence.

**Table:**

- One row per group, or per item without groups: `[name, balance]`, plus `items` when grouped.
- Sorted by balance (largest first), then by name. At most 50 rows, with `truncated` set.

**Numbers trace:** summary and table numbers trace through the existing analysis record (ADR
0051), so verify works unchanged.

### Telling the model

- **Planner.** The planner's `analysis` field gains `balance` (it comes from `StatsKind`). The plan
  prompt describes it as "what remains at the end of a day: debt owed, stock on hand, a batch
  left".
- **Directive.** When the plan names `balance`, the directive is:

  > call analyze with kind 'balance' and one query that returns one row per movement:
  >
  > - x is its date;
  > - y is its amount, + when it raises the balance and − when it lowers it;
  > - the first dimension is the item each movement belongs to;
  > - the second dimension is the group, when the question adds items up by one;
  > - as_of is the day.
  >
  > Use UNION ALL to put increases and decreases in one query, and leave out the movements the
  > documents exclude. For ages, give opened and ages. Answer with the numbers it returns, and do
  > arithmetic on them with run_sql if needed.
- **Tool and guide text.** The tool description and `ANALYSIS_GUIDE` gain one sentence each. Both
  are sent only when `analyze` is offered, so runs without analysis keep their bytes (the pinned
  hash).

### Web

`analysis.ts` gains a `balance` headline in both languages: "{total} remains in {items} items at
the end of {as_of}", and the new note codes. The card shows the headline and notes; the table is
in the evidence panel. There is no chart, and no
button (a balance has no "why").

### Measuring

**Code checks ($0):**

- **Unit tests** of the computation on small frames:
  - cut-off with timestamps;
  - overpaid items not netted;
  - groups, and the null group;
  - aging with `as_of`-day items;
  - truncation.
- **Argument tests.**
- **One sandbox integration test.**

**Expressiveness check ($0, by hand):** for 4 of the 8 regression misses (debt count, top 3 debtors,
aging, batch), write the movement query by hand against the dev build and confirm that `balance`
returns the expected answer. This proves the primitive can express them. It does not show that the
model will write those queries.

**Question set `balance`:**

- Added to `eval/splits/splits.json` by a script, without touching the other sets.
- Dev-shop questions whose text names debt, stock, batches, or expiry.
- Not in `bootstrap`, `smoke`, or `regression`.
- A seeded sample of 30, at most 3 per shop.

**Agent runs (ask first, about $0.10–0.15 for both):**

- Graph agent with `--analysis`, once before and once after on the same build. The before run
  uses `main` as it is now (d50981f), where `analyze` has no `balance`. Both need the sandbox
  image rebuilt from their own code.
- Report correct, wrong, abstained, budget stops, and how often `balance` was called.
- One run each is noisy (about 9 points), so read question by question.

## Builder check (self, no subagent)

A reviewer read this design as the builder would, and settled these calls without the user. Each
is listed here so it can be checked.

- **Signature.** `StatsDataset.stats` and `StatsRun` gain `as_of`, `opened`, and `ages`. The
  sandbox entry passes them through.
- **Coverage.** The coverage check (`_coverage`) still runs on `x`. An `as_of` after the data
  ends is allowed: a balance today, after the last movement, is a normal question.
- **Code location.** The computation lives in its own module, because `stats.py` is already 466
  lines. `run_stats` dispatches to it.

## Left to the builder

- Wording of messages, notes, and headlines.
- Pandas details.
- Where the null group sorts.
- Test fakes.
- The script that draws the question set, which must be deterministic.
