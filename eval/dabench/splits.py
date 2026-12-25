"""Split InfiAgent-DABench into dev and test by CSV file, once:

uv run python -m eval.dabench.splits           # print the split the pinned data gives
uv run python -m eval.dabench.splits --write   # write splits.json, only if it does not exist

Questions on one file share its columns and patterns, so a file's questions all fall on one side.
Test is read only as aggregates (docs/design/2026-12-23-dabench-eval.md). splits.json holds file
names and question ids, never question text.
"""

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any

from eval.dabench.download import DABENCH_DIR, QUESTIONS_FILE, SOURCE_SHA

SPLITS_PATH = Path(__file__).resolve().parent / "splits.json"
SEED = 20261223
TEST_MIN = 128


def load_questions(dabench_dir: Path = DABENCH_DIR) -> list[dict[str, Any]]:
    lines = (dabench_dir / QUESTIONS_FILE).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def make_split(
    questions: list[dict[str, Any]], seed: int = SEED, test_min: int = TEST_MIN
) -> dict[str, Any]:
    """Shuffle the file names with the seed, then give files to test in that order until test
    holds at least test_min questions; the rest is dev."""
    by_file: dict[str, list[int]] = {}
    for row in questions:
        by_file.setdefault(row["file_name"], []).append(row["id"])
    files = sorted(by_file)
    random.Random(seed).shuffle(files)  # noqa: S311 (a reproducible split, not a secret)
    test_files: list[str] = []
    test_count = 0
    for name in files:
        if test_count >= test_min:
            break
        test_files.append(name)
        test_count += len(by_file[name])
    dev_files = [name for name in files if name not in test_files]
    return {
        "seed": seed,
        "source_sha": SOURCE_SHA,
        "test_min": test_min,
        "dev_files": sorted(dev_files),
        "test_files": sorted(test_files),
        "dev_ids": sorted(i for name in dev_files for i in by_file[name]),
        "test_ids": sorted(i for name in test_files for i in by_file[name]),
    }


def load_split(path: Path = SPLITS_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def split_ids(split: dict[str, Any], name: str) -> set[int]:
    """The benchmark ids of "dev", "test", or "all"."""
    if name == "all":
        return set(split["dev_ids"]) | set(split["test_ids"])
    if name not in ("dev", "test"):
        raise ValueError(f"unknown split {name!r}")
    return set(split[f"{name}_ids"])


def main() -> int:
    parser = argparse.ArgumentParser(description="Split InfiAgent-DABench by CSV file.")
    parser.add_argument("--dabench-dir", type=Path, default=DABENCH_DIR)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    split = make_split(load_questions(args.dabench_dir))
    for side in ("dev", "test"):
        print(f"{side}: {len(split[f'{side}_files'])} files, {len(split[f'{side}_ids'])} questions")
    if args.write:
        if SPLITS_PATH.exists():
            print(f"error: {SPLITS_PATH} exists and is never regenerated", file=sys.stderr)
            return 1
        SPLITS_PATH.write_text(json.dumps(split, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {SPLITS_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
