"""Money limits for jobs that call a model. A job may spend up to the per-run limit, and never
more than its workspace has left for the day. See docs/adr/0022."""

from dataclasses import dataclass

from da_agent.agent.deep_plan import MAX_PARTS
from da_agent.llm.client import RunBudget
from da_agent.storage.db import connect
from da_agent.storage.jobs import Job
from da_agent.storage.ledger import PostgresCostLedger, daily_budget, spent_today
from da_agent.worker.worker import PermanentJobError


@dataclass(frozen=True)
class WorkspaceBudgets:
    url: str
    daily_usd: float
    run_usd: float
    run_tokens: int | None = None
    schema: str | None = None
    # A deep run's own limit (ADR 0062): it makes several runs' worth of calls. None: run_usd.
    deep_usd: float | None = None

    def for_job(self, job: Job, run_id: str | None = None) -> RunBudget:
        """The budget for one job, or PermanentJobError if the workspace has nothing left today.

        The run's own earlier spending, from attempts before a retry, counts toward its limit.
        run_id names a run started from the job, such as a golden rerun (ADR 0043): its limit is
        what the workspace has left, without the job's past spending."""
        with connect(self.url, schema=self.schema) as conn:
            limit = daily_budget(conn, job.workspace_id, self.daily_usd)
            left = limit - spent_today(conn, job.workspace_id)
            if left <= 0:
                raise PermanentJobError(
                    f"the workspace has reached its daily model budget (${limit:.2f}); "
                    "try again tomorrow"
                )
            spent = PostgresCostLedger(conn).totals(run_id or str(job.id)).cost_usd
        per_run = self.run_usd
        if job.payload.get("deep") and self.deep_usd is not None:
            per_run = self.deep_usd
        tokens = self.run_tokens
        if job.payload.get("deep") and tokens is not None:
            # Every call of a deep run counts under its job id: the plan, each part, the report.
            tokens *= MAX_PARTS + 2
        return RunBudget(max_total_tokens=tokens, max_cost_usd=min(per_run, spent + left))
