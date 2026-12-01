"""Dataset jobs and the dataset opener used by run jobs.

- An ingest job runs the ingestion pipeline on an upload (an LLM proposes the spec, sandboxes parse
  and build), installs the build under datasets_root/<dataset id>, and marks the dataset proposed.
- A build job rebuilds an upload with the spec the user edited, without a model call.
- The opener gives a run job a ready dataset of its own workspace, and nothing else.

A failed ingest or build is an outcome for the user, not a job failure: the dataset is marked
failed with a readable reason and the job completes. See docs/adr/0019.
"""

import re
import shutil
import threading
from pathlib import Path
from typing import Any
from uuid import UUID

from da_agent.agent.loop_types import Document
from da_agent.ingestion.build import BuildReport, ColumnBuild
from da_agent.ingestion.pipeline import (
    PreparedDataset,
    parse_problems,
    prepare_dataset,
    rebuild_dataset,
)
from da_agent.ingestion.spec import DatasetSpec
from da_agent.llm.client import LLMClient
from da_agent.runner.runner import SandboxRunner
from da_agent.storage.dataset_versions import DatasetVersionStore
from da_agent.storage.datasets import DatasetRecord, DatasetStore
from da_agent.storage.db import connect
from da_agent.storage.jobs import Job
from da_agent.storage.sandbox_dataset import QueryRunner, SandboxDataset
from da_agent.worker.insights import insights_summary
from da_agent.worker.limits import WorkspaceBudgets
from da_agent.worker.worker import PermanentJobError

DESCRIPTION_DOCUMENT = "Description from the uploader"
FAILURES = {
    "ingest_failed": "The uploaded files could not be read.",
    "build_failed": "The data could not be built into tables.",
    "proposal_failed": "The model could not propose tables for the new files.",
    "choices_invalid": "The choices could not be applied to these files.",
    "quality_failed": "Rows in the new files still fail the quality checks.",
    "version_failed": "The new files could not be checked.",
    "unavailable": "A service needed to check the new files was unavailable. Add the files again.",
}
# A directory under datasets_root or uploads_root: one level, as the Runner's `_child` accepts.
DIRECTORY_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


def _summary(prepared: PreparedDataset, report: BuildReport) -> dict[str, Any]:
    """What the user reviews before approving: tables, parse problems, and the pipeline's fixes."""
    return {
        "status": prepared.status,
        "tables": [
            {
                "name": t.name,
                "rows": t.rows,
                "row": t.description,
                "columns": len(t.columns),
                "profile": [_column_profile(c) for c in t.columns],
            }
            for t in report.tables
            if t.error is None
        ],
        "problems": parse_problems(report),
        "proposal_problems": prepared.proposal.problems if prepared.proposal else [],
        "dropped_rules": prepared.dropped_rules,
        "deduplicated": prepared.deduplicated,
    }


def _column_profile(column: ColumnBuild) -> dict[str, Any]:
    """One column as people see it in the data overview (docs/design/2026-11-14-data-overview.md).
    Hidden columns are not in the clean table, so they have no profile."""
    dates = column.type in ("date", "datetime")
    profile: dict[str, Any] = {
        "name": column.name,
        "type": column.type,
        "filled": column.non_blank,
        "parsed": column.parsed,
        "failed_samples": column.failed_samples,
        "distinct": column.distinct,
        "min": column.min_value if dates else column.number_min,
        "max": column.max_value if dates else column.number_max,
        "mean": column.number_mean,
        "top": [{"value": v.value, "rows": v.rows} for v in column.top_values],
    }
    if column.status_groups:
        # Read-only in the review (docs/design/2026-11-29-status-groups.md): label -> values.
        groups: dict[str, list[str]] = {}
        for value, label in column.status_groups.items():
            groups.setdefault(label, []).append(value)
        profile["groups"] = groups
        profile["unmapped"] = [{"value": v.value, "rows": v.rows} for v in column.unmapped]
    return profile


def _install(build_dir: Path, root: Path, name: str) -> None:
    """Move a build into place as root/name, replacing an older build there: a retried job finds
    the directory its earlier attempt installed. `name` is a dataset id or `<id>-v<n>`."""
    if not DIRECTORY_NAME.fullmatch(name):
        raise ValueError(f"invalid dataset directory name {name!r}")
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    old = target.with_name(target.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if target.exists():
        target.rename(old)
    shutil.move(str(build_dir), target)
    shutil.rmtree(old, ignore_errors=True)


def _remove_ingest(prepared: PreparedDataset) -> None:
    """Remove the parsed upload this job's ingest left in staging. Nothing reads it after the job:
    the build is installed and the summary is already in memory."""
    if prepared.ingest.output_dir is not None:
        shutil.rmtree(prepared.ingest.output_dir, ignore_errors=True)


def _dataset_id(job: Job) -> UUID:
    try:
        return UUID(str(job.payload.get("dataset_id")))
    except ValueError as error:
        raise PermanentJobError("the job names no valid dataset") from error


class _DatasetJob:
    def __init__(
        self, *, url: str, schema: str | None = None, runner: SandboxRunner, datasets_root: Path
    ) -> None:
        self.url = url
        self.schema = schema
        self.runner = runner
        self.datasets_root = datasets_root

    def _record(self, store: DatasetStore, job: Job) -> DatasetRecord:
        record = store.get(_dataset_id(job), job.workspace_id)
        if record is None:
            raise PermanentJobError("dataset not found")
        return record

    def _finish(
        self, store: DatasetStore, record: DatasetRecord, prepared: PreparedDataset
    ) -> BuildReport | None:
        """Install the build and return its report, or mark the dataset failed and return None."""
        build = prepared.build
        if (
            build is None
            or build.status != "ok"
            or build.report is None
            or build.output_dir is None
        ):
            store.mark_failed(record.id, FAILURES.get(prepared.status, FAILURES["build_failed"]))
            return None
        _install(build.output_dir, self.datasets_root, str(record.id))
        return build.report


class IngestHandler(_DatasetJob):
    def __init__(
        self,
        *,
        url: str,
        schema: str | None = None,
        runner: SandboxRunner,
        llm: LLMClient,
        datasets_root: Path,
        budgets: WorkspaceBudgets | None = None,
        layout_llm: LLMClient | None = None,
    ) -> None:
        super().__init__(url=url, schema=schema, runner=runner, datasets_root=datasets_root)
        self.llm = llm
        # Reads sheet layouts; the question model unless DA_AGENT_INGEST_ROUTES names another.
        self.layout_llm = layout_llm or llm
        # When set, the spec proposal may spend only what the workspace has left today.
        self.budgets = budgets

    def __call__(self, job: Job, lost: threading.Event) -> dict[str, Any]:
        with connect(self.url, schema=self.schema) as conn:
            store = DatasetStore(conn)
            record = self._record(store, job)
            budget = self.budgets.for_job(job) if self.budgets is not None else None
            prepared = prepare_dataset(
                str(record.id), self.runner, self.llm, run_id=str(job.id),
                description=record.description, budget=budget, layout_llm=self.layout_llm,
            )  # fmt: skip
            try:
                report = self._finish(store, record, prepared)
                if report is not None:
                    built = prepared.spec or DatasetSpec(tables=[])
                    documents = prepared.ingest.report.documents if prepared.ingest.report else []
                    summary = _summary(prepared, report)
                    summary["insights"] = insights_summary(
                        self.runner, str(record.id), built, report
                    )
                    store.mark_proposed(
                        record.id, built.model_dump(mode="json"), summary, documents
                    )
            finally:
                _remove_ingest(prepared)
        return {"status": prepared.status}


class BuildHandler(_DatasetJob):
    def __call__(self, job: Job, lost: threading.Event) -> dict[str, Any]:
        with connect(self.url, schema=self.schema) as conn:
            store = DatasetStore(conn)
            record = self._record(store, job)
            if record.status != "building" or record.spec is None:
                raise PermanentJobError(f"the dataset is {record.status}, not waiting for a build")
            spec = DatasetSpec.model_validate(record.spec)
            prepared = rebuild_dataset(str(record.id), self.runner, spec)
            try:
                report = self._finish(store, record, prepared)
                if report is not None:
                    summary = _summary(prepared, report)
                    summary["insights"] = insights_summary(
                        self.runner, str(record.id), prepared.spec or spec, report
                    )
                    store.mark_ready(record.id, summary)
            finally:
                _remove_ingest(prepared)
        return {"status": prepared.status}


class DatasetOpener:
    """Opens a ready dataset for a run job, only for the workspace that owns it."""

    def __init__(
        self, *, url: str, schema: str | None = None, runner: QueryRunner, datasets_root: Path
    ) -> None:
        self.url = url
        self.schema = schema
        self.runner = runner
        self.datasets_root = datasets_root

    def __call__(
        self, workspace_id: UUID, dataset_id: str, version: int
    ) -> tuple[SandboxDataset, list[Document]]:
        """The dataset as of `version`, which must be an applied version of this dataset. A run
        keeps its version, so a newer upload never changes a run in flight."""
        try:
            key = UUID(dataset_id)
        except ValueError as error:
            raise PermanentJobError("dataset not found") from error
        with connect(self.url, schema=self.schema) as conn:
            record = DatasetStore(conn).get(key, workspace_id)
            found = DatasetVersionStore(conn).get(workspace_id, key, version)
        if record is None:
            raise PermanentJobError("dataset not found")
        if record.status != "ready":
            raise PermanentJobError(f"the dataset is not ready to be queried ({record.status})")
        if found is None or found.status != "applied" or not found.build_dir:
            raise PermanentJobError("dataset version not found")
        dataset = SandboxDataset.open(self.runner, self.datasets_root, found.build_dir)
        rows = record.documents if found.documents is None else found.documents
        documents = [Document(d["path"], d["text"]) for d in rows]
        if record.description:
            documents.append(Document(DESCRIPTION_DOCUMENT, record.description))
        return dataset, documents
