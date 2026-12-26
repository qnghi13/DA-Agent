# Fixed-analysis eval

Measures the `analyze` tool ([ADR 0051](../../docs/adr/0051-fixed-analyses.md)) on a synthetic shop
whose answers are known in advance. No DataMate data.

- `generate.py` writes `shop/orders.csv` (about 22,000 orders, June 2024 to 26 November 2026,
  gitignored) and `questions.jsonl` (committed), seeded so the bytes never change. Planted:
  - October 2026 falls against September, carried by branch Q1, mostly food;
  - 1–26 November falls against 1–26 October, led by GrabFood;
  - drinks grow every month, every December sells more;
  - three days sell five times a normal day;
  - discount and quantity move together.
- `questions.jsonl` has 21 questions: 14 need an analysis, and 7 are controls that need none. Each
  has checks code grades. Five were added on 2026-12-26 for `compare_groups` and `distribution`
  ([ADR 0065](../../docs/adr/0065-statistical-tests.md)), so compare older runs on the first 16.
- `score.py` grades an answer: the right kind of analysis (none for a control), and its checks.
- `spec.json` is the approved spec of the shop, so the build calls no model.

```bash
docker build -f sandbox/Dockerfile -t da-agent-sandbox:dev .
uv run python -m eval.analysis.run --output-dir eval/reports/analysis-build --build-only   # $0
uv run --env-file .env python -m eval.analysis.run --routes groq:openai/gpt-oss-20b \
    --output-dir eval/reports/analysis-1 --attempts 3        # real model calls: ask first
```

Deep analysis (ADR 0062) on the same shop, 5 open questions read by hand, about $0.03:

```bash
uv run --env-file .env python -m eval.analysis.deep --routes groq:openai/gpt-oss-20b \
    --output-dir eval/reports/deep-1
```

Results go to the output folder (`results.jsonl`, `metrics.json`); `eval/reports/` is gitignored.
The exit criteria per attempt: the right kind on at least 11 of 14 analysis questions, 10 of 14
correct, and at least 6 of 7 controls without an analysis. Before 2026-12-26, with 16 questions,
they were 8 of 10, 7 of 10, and 5 of 6.
