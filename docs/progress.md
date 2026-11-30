# Progress

Loaded into every session; keep it under 60 lines and replace stale content. **Last updated:** 2026-11-30 (value hints)
**Phase:** product, deeper analysis for non-technical users, in order B -> C -> D (user,
2026-11-26): B fixed analyses (done), C insight cards, D multi-step deep analysis. The Zalo
challenge ended 2026-11-25: its limits no longer apply; its data stays private.
## Next step
- **General layouts** (ADR 0052, note 29) on `main`: dev 30 -> 48/49, held-out once 38/47, public
  test v2 17/17 (`docs/eval/layout.md`). v2 build fixes (ADRs 0053–0055) merged (a6c973a).
- **Schema context audit** (2026-11-29, $0, the +67 `regression` run, 48 misses): status
  variants not grouped 15, multi-step debt/stock 13, question reading 11, spelling variants 3,
  period 3, format 2, hidden name 1. Column descriptions echo the name or are empty (77%): not
  added. Old dev specs still hide customer names (biz_102/114/115/121, pre-ADR 0053).
- **Spelling merges** (ADR 0056, note 30), on `main`: build merges case,
  spaces, tone placement, unaccented names; no fuzzy. $0 checks: 24/24 dev rebuilt
  (`eval/reports/rebuild-spellings`), 89,570 cells, no row count change; the +67 run's SQL
  rerun: 4 wrong -> right, 0 right changed; v2 padded ids merged (orders 18,453 -> 16,563,
  staff 680 -> 300). No eval run (user). Layer 2, value hints (ADR 0058), on `main`:
  an empty `run_sql` with a missing text value gets the closest values; on
  the +67 run's 57 empty queries ($0): 38 hinted, 24 name the needed value, 14 "none close", 0 wrong.
- **Status groups** (ADR 0057, note 31, design + plan 2026-11-29), on `main`,
  a model step after the build labels transaction states, `<col>_group` column,
  agent guide only when groups exist. Dev 3 runs: 115/115 values, 24/24 columns, 0/82 false.
  v2 (unseen): blank cells of note columns now labelled, empty replies asked again; 16-17/17,
  3/3, 0/18. "bom hàng" ambiguous, prompt not tuned on v2. Next: agent eval with groups (ask).
- **Analysis tools B** (ADR 0051, note 28, design + plan 2026-11-26) on `main`: `analyze` with
  explain_change, trend, forecast, correlation, outliers in the sandbox; card, "Vì sao thay đổi?".
  Checked in the running app ($0.006). Eval ($0.042, 3 attempts): right kind 8/10 each,
  correct 6/8/7 of 10, controls 6/6 without analysis. `smoke` graph +17 off vs +14 on ($0.13,
  one run each: noise). Next: fix the eval's ambiguous drinks question, suggest dimensions to
  the model (it misses branch), then project C (insight cards). Known gaps: the design doc.
- **Dataset deletion** (ADR 0050, note 27) on `main`, checked in the running app; Phoenix
  traces and golden rerun reports are not deleted (threat model).
- **Garbled tool calls** (ADR 0049): `regression` +61 -> **+67** (102/35/13, $0.280). One-shot
  baseline (ADR 0048) +42: the gap is mostly coverage. Open: `LIMIT 1` ties.
- On `main`: Vietnamese UI (ADR 0046), answer language by code (ADR 0047), add files (0045).
0. Metric definitions (ADR 0036, note 16): eval +1 -> +7; other readings removed (ADR 0037).
   Harness track done (ADRs 0038–0044, notes 17–23): manifest, record/replay, pass^k (one-run
   gains under ~9 points are noise), breaker, cancel, feedback, SLOs; later, an LLM judge.
1. v0.1.0 released (ADR 0028); holdout ran once (+44, never rerun). Open: an absent `product_id`
   guessed (run 97d7bc1f; a UI guardrail); `\uXXXX` escapes in SQL text (2 runs in all reports).
## Baselines (Groq `gpt-oss-20b`, before 559f88a): `regression` +53 (93/40/17), holdout +44.
## Done
- ADRs 0001–0058, notes 01–31. Scorer 3000/3000; splits in `eval/splits/splits.json`.
- Agent, sandbox (escape tests pass), backend over HTTP, reports; RAG cut (note 05).
  `datasets-dev/`: 24/24 ok, parse 99.98%+, exclusion precision and recall 100%.
## Not verified
- Pyright: 0 errors in src, eval, sandbox, scripts, and in CI (2026-11-23); tests not checked
  (184 errors, mostly fakes). No real call: Gemini, `openrouter`, `vllm` (serve.sh untested on a
  GPU). Postgres tests need `uv run --env-file .env pytest`.
## Waiting on the user
- No rows, questions, rulebook, or answers in any commit or image (organiser rules). When the
  challenge ends: delete `train/`, `eval/reports/`, and Docker volumes with eval data.
## Spend so far: about $4.57 (agent runs $3.55, spec proposals $0.61, layouts $0.26, demos $0.08, status groups $0.06).
- Open: Vietnamese chart requests drew a chart in 1 of 3 Groq runs (`make_chart` text is English).
## Watch out
- 30 questions on Groq cost about $0.05–0.10, and results vary run to run: compare totals.
  Scorer: a wrong `type` is wrong; table columns match by name only if all names match.
- Do not regenerate `splits.json`, and never read data from its holdout shops: the one
  holdout run is done. `eval/reports/` is gitignored, so publish only aggregates in `docs/eval/`.
