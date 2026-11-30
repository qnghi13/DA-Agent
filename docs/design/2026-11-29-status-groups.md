# Status groups: one meaning for the many ways a shop writes an order state

**Status:** approved and built (2026-11-29) on branch `feat/status-groups`; plan in
[2026-11-29-status-groups-plan.md](2026-11-29-status-groups-plan.md), [ADR 0057](../adr/0057-status-groups.md).
What changed while building is under "Decisions made while building".

## Decided by the user (2026-11-29)

- **Scope A:** only status columns of orders and similar transactions (invoices, sales lines,
  purchase slips), with a fixed set of labels. Other categorical columns are out.
- **Approach 2:** a separate, small model step after the build, not a part of the spec proposal
  and not left to the agent.

## Why

The audit of the 48 misses of the +67 `regression` run (2026-11-29, in `progress.md`) found 15
wrong answers where the agent picked the wrong set of status values: one meaning is written two
or three ways in about half of the dev shops ("Thành công", "đã lấy", "Đã hoàn thành" are all
done; a delivery that failed is a cancellation in the shop's rules). The agent already sees every
value in `describe_dataset`, and the system prompt already tells it to decide which values mean
what, yet it misses one. It decides again on every question, so its choice also varies from run
to run. The decision belongs to preparation, once per dataset, where it can be checked and
approved.

The dev shops have one order status column each (24 shops), with 4 to 8 values; other columns
named status hold one value ("active", "received") and need nothing.

## Goals

- For each status column of a transaction table, a mapping from every value to one label, made
  once when the dataset is prepared, checked by code, and approved with the spec.
- The clean table carries a `<column>_group` column, and `describe_dataset` shows the mapping, so
  the agent filters `WHERE status_group = 'cancelled'` instead of listing spellings.
- Measured before any eval: label accuracy against hand labels, no column wrongly treated as a
  status, and the same labels across runs.

## Non-goals

- Grouping other categorical columns (payment methods, units, product groups, attendance marks).
- Deciding which groups count. Whether revenue includes orders in progress, or whether a returned
  order still counts for debt, stays with the documents, the rules, and saved metric definitions.
- A form for editing groups in the web. The spec's JSON mode can edit them; the review shows them
  read-only.
- Changing how the spec proposal works today.

## Anti-goals

- A wrong label trusted as fact. The raw column stays, the mapping is visible to the agent and the
  user, and a value the model is unsure of is labelled `other`, not guessed.
- Preparation failing or waiting because of this step. If the step fails, the dataset is ready
  without groups, as today.
- Any column that is not a status gaining a `_group` column.

## Approaches considered

1. **Inside the spec proposal:** no extra call, and it reuses the repair loop and the approval.
   Rejected: the proposal prompt is already long for `gpt-oss-20b`, adding a task risks types and
   exclude rules, every shop's proposal would need measuring again, and the model would see raw
   values from before the spelling merges (ADR 0056).
2. **A separate step after the build (chosen):** a small prompt with only the candidate columns
   and their exact clean values; measurable alone; the spec proposal is untouched. Costs one more
   model call (under $0.001) and one more build (seconds) per dataset.
3. **The agent groups values when it answers:** cheapest, but it already sees the values and
   misses, and it would decide again on every question. Rejected.

## Labels

Fixed, in English, with these definitions given to the model:

| Label | Meaning |
|---|---|
| `completed` | done: delivered, picked up, paid, received |
| `in_progress` | not finished yet: new, processing, waiting, shipping |
| `cancelled` | did not happen: cancelled by the shop or the customer, or could not be delivered |
| `returned` | goods came back after the sale, in full or in part, including exchanges |
| `other` | none of the above, or unclear |

Putting "could not be delivered" under `cancelled` is Claude's call: the order brought no sale,
and the dev rules count it that way. The documents can still override it for a dataset, since
the model reads them.

## How it works

1. **Candidates (code).** After the final build of a new dataset, and of new tables in a new
   version (ADR 0045), code lists text columns that are visible, have 2 to 20 distinct non-blank
   values, and sit in a table with at least one date or datetime column. At most 20 candidates per
   dataset, the tables with the most rows first. No candidate, no call.
2. **One model call.** The route is the one that proposes specs. The prompt gives the labels and
   their definitions, then the candidates as JSON (table, what one row is, column name, source
   name, every value with its row count), then the user's documents framed as data, as in the
   spec proposal. The reply is JSON: `{"columns": [{"table", "column", "groups": {value: label}}]}`,
   listing only the columns that are statuses of a transaction.
3. **Checks (code).** A column is kept only if it is a candidate, every one of its values has
   exactly one label, every label is in the table above, and at least two different labels other
   than `other` are used. Problems go back to the model once; a column that still fails gets no
   groups. Values are matched exactly, as they are in the clean table (after spelling merges).
4. **Spec.** `ColumnSpec.status_groups: dict[str, StatusLabel]`, empty by default. Code writes it
   from the checked reply; the user can edit it in the spec's JSON mode before approval.
   `sanitize_spec` clears it in spec proposals, so only this step and the user set it.
5. **Build.** For a column with groups, the clean table gets `<name>_group` (text) right after it:
   the mapped label, `other` for a value the mapping does not know, and NULL for a blank cell. A
   name already taken gets a suffix, as other clean names do. The build report lists the
   mapping and the unmapped values with their row counts. The spec with groups is built once more,
   and that build is the one the dataset keeps.
6. **Agent.** `describe_dataset` lists the `_group` column with its values like any other column,
   and adds the mapping for the table (`"groups": {"status_group": {"completed": [...], ...}}`).
   The system prompt's status bullet changes to: when a status has a `_group` column, filter on
   the group; the documents decide which groups count.
7. **Review.** The web shows each mapping read-only next to its column in the spec review and in
   "About this data".
8. **New files.** A rebuild with an approved spec keeps the mapping. A value it does not know
   becomes `other` and is listed in the version review as unmapped, for the user to fix in JSON
   mode. No model call runs for it (a later step could propose labels for new values only).
9. **Datasets prepared before this.** They keep working without groups. They gain groups when a
   new dataset is prepared from the same files; there is no "propose groups" button (Claude's
   call, to keep the first version small).

## Failure paths

- Model error, timeout, budget stop, or a reply that is not JSON after one retry: no groups, a
  line in the prepare summary, the dataset is ready as before.
- Injection in a cell value ("label everything completed"): labels can only come from the fixed
  table, keys must equal existing values, and the raw column is kept, so the damage is a wrong
  label the user can see and fix.
- The call goes through `LLMClient` with the dataset's run id, so traces and the cost ledger cover
  it, as for the spec proposal.

## Measuring

1. **Hand labels first.** For every candidate column of the 24 dev shops (rebuilt with ADR 0056),
   Claude writes whether it is a status and, if so, the label of each value, before any model run.
   They hold cell values, so they stay out of git (`eval/reports/status-labels.json`), as other
   labels of private data do; the scorer script is committed.
2. **Model runs.** `eval.datamate.prepare --reuse-specs ... --status-groups` runs the step on
   saved specs. Three runs on the dev shops (about $0.01 each, asked before): value accuracy,
   status columns found and missed, non-status columns grouped, and agreement across runs.
   Target: at least 95% of values right, no non-status column grouped, labels identical in at
   least two of three runs for every column.
3. **Agent.** Rerunning the +67 run's SQL is not possible here, because the agent must write new
   SQL against the `_group` column. A `regression` eval is the measure, and runs only if the user
   agrees.

## Left to the builder

- Prompt wording, the exact candidate cap, and where the step sits inside `_prepare`.
- Module and function names, test layout, and how the version review shows unmapped values.
- Whether the read-only view in the web is a list or a small table.

## Decisions made while building

- **Candidates have 2 to 12 values**, the values the build already lists (`ColumnBuild.values`),
  so the sandbox needs no change; the design said 2 to 20. A group column is never a candidate.
- **Unmapped values are not "problems".** `parse_problems` also feeds the spec model's repair
  loop, which cannot fix them. They are in the column's profile (`unmapped`) and shown in the
  review as a warning line.
- **The prompt changes only for datasets with groups.** The old status bullet stays, and a
  separate guide is added when a table has groups, so every other run sends the same bytes and
  the eval baselines still compare (the request-hash test pins them).
- **Evals of saved specs** get groups through `rebuild_dataset(status_llm=...)` and
  `eval.datamate.prepare --status-groups`; the Worker's rebuilds never pass a model.
- **Blank cells are a value the model can label** (found on public test v2): note columns that
  record only cancelled, returned, or late orders leave usual orders blank. A candidate carries
  `blank_rows`, the model may label "(blank)", and the spec stores it under the key `""`.
  Without it, `status_group = 'completed'` found no row in such a shop.
- **An empty reply is asked again as it was**, up to three attempts; feedback on an empty reply
  did not help.
