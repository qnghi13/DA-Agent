# 0060: A balance analysis adds signed movements up to the end of a day

**Status:** Accepted, 2026-12-01. Extends [0051](0051-fixed-analyses.md). Design:
[balance analysis](../design/2026-12-01-balance-analysis.md).

**Context:** Debt still owed, stock on hand, and what is left of a batch are balances: every
movement up to the end of a day, added with its sign. On the +76 `regression` run, 8 of the 12
questions of this kind were not correct, and 6 of them abstained on the token budget after 7 to 9
turns of exploring. Stock and accounting systems treat these the same way:

- Odoo stock moves;
- journal lines;
- receivables aging in QuickBooks and Xero;
- semi-additive measures in BI tools.

In each, the movements carry the meaning and a fixed rule adds them up to a cut-off.

**Decision:**
- **The model gives the movements.** `analyze` gains kind `balance`. The model writes one query
  that returns one row per movement:
  - `x` is the movement's date or time;
  - `y` is its signed amount;
  - `dimensions` are 0 to 2 columns: the item (an order, a product, a batch), then optionally a
    group (a customer);
  - `as_of` is the day;
  - optionally, `opened` and up to 5 `ages` for debt by age.

  Which movements count (COD, cancelled orders, returns) stays the model's choice from the
  documents. Code knows no shop's rules.
- **Code computes the rest, in the sandbox:**
  - **Day end.** Every movement up to the end of `as_of` counts, at any time of day. Later ones
    are left out with a note.
  - **Open items.** Movements are added per item. Only items above zero count, so an overpaid
    order never offsets another. Items below zero go into a note.
  - **Groups.** Open items are added up by group. Items without a group count in the total and
    show as an empty group.
  - **Ages.** Each open item is bucketed by the days since its earliest `opened`.
- **Checks before any sandbox.** The Worker checks the arguments before a sandbox starts: an ISO
  `as_of`, at most 2 dimensions, `opened` only with an item, and `ages` that increase and come with
  `opened`.
- **When the model is told about it.** The plan's `analysis` field, the tool description, and the
  analysis guide name `balance`. A directive tells the loop how to write the movements. All of
  this text is sent only when `analyze` is offered, so runs without analysis keep their bytes. A
  test pins this.
- **In the web.** The card shows a headline in both languages and the notes; the table is in the
  evidence panel. There is no chart and no "why" button.

**Consequences:**
- **Checked by hand on 4 of the 8 misses ($0).** Movement queries written by hand against the dev
  builds, run through `balance` in process, give the expected answer for all four: customers
  owing, the top 3 debtors (ids and amounts), debt by age (all three groups), and the batch nearest
  expiry. This shows that the analysis can express these questions. It does not show that the
  model writes these queries.
- **Data the tool refuses or leaves out.** Numbers and non-ISO text in a date column are refused
  (a number would land in 1970, and 12/11/2025 could be read month first). Missing or blank items
  are left out with a note, and missing groups form the empty group.
- **Known gaps:** the web card shows the headline and notes, not the table or the age groups; those
  are in the evidence panel and the model's answer. A negative age (a start date after `as_of`)
  falls in no age group without a note.
- **A question set for measuring.** A `balance` question set (30 dev-shop questions, at most 3 per
  shop, outside the other sets) is in `splits.json`. The other sets are unchanged.
- **Image.** The sandbox image copies `storage/balance.py`. The Docker test caught that it was
  missing.
- **Not yet measured:** whether the agent calls `balance` and answers better. That needs the two
  agent runs in the design, and the user approves them first.

**Rejected:**
- **A ledger built at build time:** a wrong pairing of tables would be silent and would affect every
  later question.
- **A recipe in the prompt and a bigger budget:** it changes every prompt, and the agent would
  still explore.
- **Netting overpaid items against unpaid ones:** a total that looks right but mixes items.
- **Splitting stock into large and loose units in the tool:** this is arithmetic on the result,
  which `run_sql` does.
