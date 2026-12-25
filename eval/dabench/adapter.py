"""InfiAgent-DABench rows and files in the shapes the DataMate runner and ingestion use.

Each CSV file is one upload, prepared like any user upload by eval.ingestion.prepare, and each
question becomes a runner row on that upload's dataset. Nothing here reads the labels.
"""

import json
import re
import shutil
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from da_agent.agent.answer import AgentResult
from da_agent.storage.sandbox_dataset import BUILD_REPORT, QueryRunner, SandboxDataset
from eval.dabench.download import TABLES_DIR
from eval.datamate.adapter import ShopContext, UnsupportedShopError

# No question is relative to today; the paper's release date keeps "this year" well defined.
AS_OF_DATE = "2024-01-10"
_NOT_ALNUM = re.compile(r"[^a-z0-9]+")


def dataset_name(file_name: str) -> str:
    """The dataset name of a CSV file: its stem, lowercase, other characters as "_"."""
    return _NOT_ALNUM.sub("_", Path(file_name).stem.lower()).strip("_")


def dataset_names(file_names: Iterable[str]) -> dict[str, str]:
    """File name to dataset name, refusing two files with the same name."""
    names: dict[str, str] = {}
    for file_name in sorted(set(file_names)):
        name = dataset_name(file_name)
        if name in names.values():
            raise ValueError(f"two files map to the dataset name {name!r}")
        names[file_name] = name
    return names


def question_text(row: dict[str, Any]) -> str:
    return f"{row['question']}\n\n{row['constraints']}\n\nAnswer format: {row['format']}"


def runner_rows(questions: list[dict[str, Any]], ids: set[int]) -> list[dict[str, Any]]:
    """Runner rows for the given benchmark ids, in benchmark order."""
    names = dataset_names(row["file_name"] for row in questions)
    return [
        {
            "id": f"dab_{row['id']}",
            "business_id": names[row["file_name"]],
            "as_of_date": AS_OF_DATE,
            "question": question_text(row),
        }
        for row in questions
        if row["id"] in ids
    ]


def make_uploads(dabench_dir: Path, file_names: Iterable[str]) -> Path:
    """Copy each CSV into <dabench_dir>/uploads/<dataset>/<file>, one upload per file."""
    uploads = dabench_dir / "uploads"
    for file_name, name in dataset_names(file_names).items():
        target = uploads / name / file_name
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dabench_dir / TABLES_DIR / file_name, target)
    return uploads


def prepared_opener(datasets_root: Path, runner: QueryRunner) -> Callable[[str], ShopContext]:
    """Open a prepared upload's dataset, with no documents: the question carries its rules."""

    def open_dataset(name: str) -> ShopContext:
        if not (datasets_root / name / BUILD_REPORT).is_file():
            raise UnsupportedShopError(f"{name} has no prepared dataset in {datasets_root}")
        return ShopContext(SandboxDataset.open(runner, datasets_root, name), [])

    return open_dataset


def dabench_submission(question_id: str, result: AgentResult) -> dict[str, Any]:
    """The agent's answer as it is, for the reformat step: kind, value, and reason."""
    answer = result.answer
    if answer is None:
        return {"id": question_id, "kind": None, "value": None, "reason": None}
    return {"id": question_id, "kind": answer.kind, "value": answer.value, "reason": answer.reason}


def hidden_columns(datasets_root: Path, name: str) -> set[str]:
    """The source names of columns ingestion marked as personal data (ADR 0053)."""
    spec = json.loads((datasets_root / name / "spec.json").read_text(encoding="utf-8"))
    return {
        column["source"]
        for table in spec["tables"]
        for column in table["columns"]
        if column.get("sensitive")
    }
