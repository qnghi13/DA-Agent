"""Add the `balance` question set: dev-shop questions about what remains at the end of a day.

Run once with: uv run python -m eval.splits.add_balance_set --data-dir train

It adds one key to question_sets and leaves the rest of splits.json as it was. See
docs/design/2026-12-01-balance-analysis.md.
"""

import argparse
import json
import random
import re
import sys
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from eval.scorer.scoring import load_jsonl
from eval.splits.make_splits import DEFAULT_OUTPUT, SEED

SET_NAME = "balance"
SIZE, PER_SHOP = 30, 3
# Debt still owed, stock on hand, batches and expiry, written with or without accents.
BALANCE_TERMS = re.compile(
    r"con no|cong no|dang no|khach no|thieu tien|con thieu|tuoi no|"
    r"ton kho|con ton|ton cuoi|con may|han dung|het han"
)
# Money collected or repaid within a period is a flow, not a balance.
FLOW_TERMS = re.compile(r"thu hoi|tra no|thu no")


def _plain(text: str) -> str:
    folded = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    return "".join(char for char in folded if unicodedata.category(char) != "Mn")


def is_balance_question(text: str) -> bool:
    plain = _plain(text)
    return bool(BALANCE_TERMS.search(plain)) and not FLOW_TERMS.search(plain)


def balance_question_ids(
    rows: Iterable[Mapping[str, Any]],
    dev_shops: Iterable[str],
    taken: set[str],
    size: int = SIZE,
    per_shop: int = PER_SHOP,
    seed: int = SEED,
) -> list[str]:
    """At most per_shop questions from each dev shop, size in all, spread across shops."""
    dev = set(dev_shops)
    by_shop: dict[str, list[str]] = defaultdict(list)
    for row in sorted(rows, key=lambda row: str(row["id"])):
        if (
            row["business_id"] in dev
            and row["id"] not in taken
            and is_balance_question(str(row["question"]))
        ):
            by_shop[row["business_id"]].append(str(row["id"]))
    rng = random.Random(seed)  # noqa: S311 - reproducible sampling, not security
    shops = sorted(by_shop)
    rng.shuffle(shops)
    for shop in shops:
        rng.shuffle(by_shop[shop])
        del by_shop[shop][per_shop:]
    chosen: list[str] = []
    while len(chosen) < size and any(by_shop[shop] for shop in shops):
        for shop in shops:
            if by_shop[shop] and len(chosen) < size:
                chosen.append(by_shop[shop].pop())
    return sorted(chosen)


def add_balance_set(
    path: Path, rows: list[dict[str, Any]], size: int = SIZE, per_shop: int = PER_SHOP
) -> list[str]:
    splits = json.loads(path.read_text(encoding="utf-8"))
    sets: dict[str, list[str]] = splits["question_sets"]
    taken = {question for name, ids in sets.items() if name != SET_NAME for question in ids}
    ids = balance_question_ids(rows, splits["dev_shops"], taken, size, per_shop)
    sets[SET_NAME] = ids
    path.write_text(json.dumps(splits, indent=2) + "\n", encoding="utf-8")
    return ids


def main() -> int:
    parser = argparse.ArgumentParser(description="Add the balance question set to splits.json.")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    ids = add_balance_set(args.output, load_jsonl(args.data_dir / "questions.jsonl"))
    print(f"wrote {len(ids)} questions to the {SET_NAME} set of {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
