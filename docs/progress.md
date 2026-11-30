# Progress

Loaded into every session; keep it under 60 lines and replace stale content. **Last updated:** 2026-11-30 (schema facts and guards)
**Phase:** product, deeper analysis for non-technical users, in order B -> C -> D (user,
2026-11-26): B fixed analyses (done), C insight cards, D multi-step deep analysis. The Zalo
challenge ended 2026-11-25: its limits no longer apply; its data stays private.
## Next step
- **General layouts** (ADR 0052, note 29) on `main`: dev 48/49, v2 17/17; v2 fixes (0053–0055).
- **Schema facts and guards** (ADR 0059, note 32, design + plan 2026-11-30), branch
  `feat/schema-facts` (committed, not merged): distinct counts and frequent values (walk-ins) in
  the schema, a note and one send-back for `timestamp <= 'day'`, date-shaped text answers become
  `date`, a `number` answer to a "%" question is sent back once. $0: frequent 12/12 dev, 2/2 v2,
  0 false; replay of the +76 run touches 3 + 3 misses and no correct answer. Next: one
  `regression` run (ask first), then group 2: a fixed "balance as of a day" analysis (debt,
  stock, batch; 9 misses). Audit of the +76 run's 42 misses in `docs/eval/README.md`.
- **Spelling merges** (ADR 0056, note 30), on `main`: build merges case,
  spaces, tone placement, unaccented names; no fuzzy. $0 checks: 24/24 dev rebuilt
  (`eval/reports/rebuild-spellings`), 89,570 cells, no row count change; the +67 run's SQL
  rerun: 4 wrong -> right, 0 right changed; v2 padded ids merged (orders 18,453 -> 16,563,
  staff 680 -> 300). No eval run (user). Layer 2, value hints (ADR 0058), on `main`:
  an empty `run_sql` with a missing text value gets the closest values; on
  the +67 run's 57 empty queries ($0): 38 hinted, 24 name the needed value, 14 "none close", 0 wrong.
  `regression` once after all three (2026-11-30, $0.31): +67 -> **+76** (108/32/10); 17 gained,
  11 lost, none of the losses from a group or a hint (`docs/eval/README.md`).
- **Status groups** (ADR 0057, note 31) on `main`: a model step labels transaction states,
  `<col>_group` column. Dev 115/115 values, 24/24 columns, 0/82 false; v2 16-17/17, 3/3, 0/18
  ("bom hàng" ambiguous). Agent eval: see value hints above.
- **Analysis tools B** (ADR 0051, note 28, design + plan 2026-11-26) on `main`: `analyze` with
  explain_change, trend, forecast, correlation, outliers in the sandbox; card, "Vì sao thay đổi?".
  Checked in the running app ($0.006). Eval ($0.042, 3 attempts): right kind 8/10 each,
  correct 6/8/7 of 10, controls 6/6 without analysis. `smoke` graph +17 off vs +14 on ($0.13,
  one run each: noise). Next: fix the eval's ambiguous drinks question, suggest dimensions to
  the model (it misses branch), then project C (insight cards). Known gaps: the design doc.
- On `main`: garbled tool calls (ADR 0049, +61 -> +67), dataset deletion (0050), Vietnamese UI
  (0046), answer language by code (0047), add files (0045).
0. Metric definitions (ADR 0036, note 16): eval +1 -> +7; other readings removed (ADR 0037).
   Harness track done (ADRs 0038–0044, notes 17–23): manifest, record/replay, pass^k (one-run
   gains under ~9 points are noise), breaker, cancel, feedback, SLOs; later, an LLM judge.
1. v0.1.0 released (ADR 0028); holdout ran once (+44, never rerun). Open: an absent `product_id`
   guessed (run 97d7bc1f; a UI guardrail); `\uXXXX` escapes in SQL text (2 runs in all reports).
## Baselines (Groq `gpt-oss-20b`, before 559f88a): `regression` +53 (93/40/17), holdout +44.
## Done
- ADRs 0001–0059, notes 01–32. Scorer 3000/3000; splits in `eval/splits/splits.json`.
- Agent, sandbox (escape tests pass), backend over HTTP, reports; RAG cut (note 05).
  `datasets-dev/`: 24/24 ok, parse 99.98%+, exclusion precision and recall 100%.
## Not verified
- Pyright: 0 errors in src, eval, sandbox, scripts, and in CI (2026-11-23); tests not checked
  (184 errors, mostly fakes). No real call: Gemini, `openrouter`, `vllm` (serve.sh untested on a
  GPU). Postgres tests need `uv run --env-file .env pytest` and a test Postgres on port 5433
  (refused on 2026-11-30, so schema facts ran without them: 1792 passed, Postgres skipped).
## Waiting on the user
- No rows, questions, rulebook, or answers in any commit or image (organiser rules). When the
  challenge ends: delete `train/`, `eval/reports/`, and Docker volumes with eval data.
## Spend so far: about $4.88 (agent runs $3.86, spec proposals $0.61, layouts $0.26, demos $0.08, status groups $0.06).
- Open: Vietnamese chart requests drew a chart in 1 of 3 Groq runs (`make_chart` text is English).
## Watch out
- 30 questions on Groq cost about $0.05–0.10, and results vary run to run: compare totals.
  Scorer: a wrong `type` is wrong; table columns match by name only if all names match.
- Do not regenerate `splits.json`, and never read data from its holdout shops: the one
  holdout run is done. `eval/reports/` is gitignored, so publish only aggregates in `docs/eval/`.
