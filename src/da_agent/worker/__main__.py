"""Run a worker: python -m da_agent.worker. Settings come from the environment (da_agent.config).

The worker claims ingest, build, version, run, export, query, and delete jobs, runs sandboxes
through the Runner, and records every model call in Postgres. SIGTERM or Ctrl-C stops it after the
current job; if it is killed instead, the job's lease runs out and another worker continues it.
"""

import os
import signal
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

import psycopg

from da_agent.agent.loop_types import AgentLimits
from da_agent.config import ConfigError, Settings
from da_agent.llm.client import LLMClient
from da_agent.llm.factory import build_routes
from da_agent.llm.pg_ratelimit import limiter_connection
from da_agent.llm.resilience import build_limiter
from da_agent.manifest import build_manifest
from da_agent.runner.client import RunnerClient
from da_agent.runner.runner import Runner, RunnerConfig, SandboxRunner
from da_agent.storage.db import connect, migrate
from da_agent.storage.ledger import PostgresCostLedger
from da_agent.storage.versions import register_version
from da_agent.telemetry.metrics import llm_metrics, serve, worker_metrics
from da_agent.telemetry.tracing import configure_tracing
from da_agent.worker.datasets import BuildHandler, DatasetOpener, IngestHandler
from da_agent.worker.deletion import DeleteHandler
from da_agent.worker.exports import ExportHandler
from da_agent.worker.limits import WorkspaceBudgets
from da_agent.worker.memory import MemoryLoader
from da_agent.worker.queries import QueryHandler
from da_agent.worker.runs import RunHandler
from da_agent.worker.staging import purge_staging
from da_agent.worker.versions import VersionHandler
from da_agent.worker.worker import Worker, WorkerConfig


def build_worker(
    settings: Settings, env: Mapping[str, str], ledger_conn: psycopg.Connection | None = None
) -> Worker:
    """A worker with a handler for every job kind. ledger_conn holds the cost ledger; one is
    opened when it is not given."""
    if not settings.routes:
        raise ValueError("DA_AGENT_ROUTES is required for the worker, such as groq:MODEL")
    roots_to_make = (
        settings.uploads_root, settings.staging_root, settings.datasets_root,
        settings.exports_root,
    )  # fmt: skip
    for root in roots_to_make:
        root.mkdir(parents=True, exist_ok=True)
    # Staging a crashed job left behind holds parsed rows; nothing links it to a dataset.
    purge_staging(settings.staging_root, now=time.time())
    runner: SandboxRunner
    if settings.runner_url and settings.runner_token:
        # Deployed: only the Runner service holds the Docker socket (ADR 0024).
        runner = RunnerClient(
            settings.runner_url, settings.runner_token, staging_root=settings.staging_root
        )
    else:
        # Local development: sandboxes start from this process.
        runner = Runner(
            RunnerConfig(
                image=settings.sandbox_image,
                datasets_root=settings.datasets_root,
                uploads_root=settings.uploads_root,
                staging_root=settings.staging_root,
                user=settings.sandbox_user,
            )
        )
    conn = ledger_conn or connect(settings.database_url, schema=settings.schema)
    routes = build_routes(settings.routes, env)
    # The breaker stays in this process; limits are shared through Postgres when configured.
    limiter = build_limiter(
        settings.rate_limiter, settings.route_limits,
        connect=lambda: limiter_connection(settings.database_url, schema=settings.schema),
    )  # fmt: skip
    ledger, metrics = PostgresCostLedger(conn), llm_metrics()
    llm = LLMClient(
        routes, ledger, breaker_policy=settings.breaker_policy, limiter=limiter, metrics=metrics,
    )  # fmt: skip
    layout_llm = llm
    if settings.ingest_routes:
        layout_llm = LLMClient(
            build_routes(settings.ingest_routes, env), ledger,
            breaker_policy=settings.breaker_policy, limiter=limiter, metrics=metrics,
        )  # fmt: skip
    agent_limits = AgentLimits(max_seconds=settings.run_max_seconds)
    # Which agent this worker runs, recorded on every attempt (ADR 0038).
    limits = {
        "agent": asdict(agent_limits), "daily_usd": settings.daily_budget_usd,
        "run_usd": settings.run_budget_usd, "run_tokens": settings.run_max_tokens,
        "deep_usd": settings.deep_run_budget_usd,
    }  # fmt: skip
    manifest = build_manifest(routes=routes, limits=limits, env=env)
    register_version(conn, manifest.version, manifest.to_json())
    database: dict[str, Any] = {"url": settings.database_url, "schema": settings.schema}
    budgets = WorkspaceBudgets(
        **database, daily_usd=settings.daily_budget_usd, run_usd=settings.run_budget_usd,
        run_tokens=settings.run_max_tokens, deep_usd=settings.deep_run_budget_usd,
    )  # fmt: skip
    roots = {"runner": runner, "datasets_root": settings.datasets_root}
    opener = DatasetOpener(**database, **roots)
    handlers: dict[str, Any] = {
        "run": RunHandler(
            llm=llm,
            datasets=opener,
            checkpoint_url=settings.database_url,
            schema=settings.schema,
            budgets=budgets,
            memory=MemoryLoader(**database),
            agent_version=manifest.version,
            limits=agent_limits,
        ),
        "ingest": IngestHandler(
            **database, **roots, llm=llm, budgets=budgets, layout_llm=layout_llm
        ),
        "build": BuildHandler(**database, **roots),
        "version": VersionHandler(
            **database, **roots, llm=llm, uploads_root=settings.uploads_root, budgets=budgets
        ),
        "export": ExportHandler(
            **database,
            runner=runner,
            exports_root=settings.exports_root,
            datasets_root=settings.datasets_root,
        ),
        "query": QueryHandler(**database, runner=runner),
        "delete": DeleteHandler(
            **database,
            uploads_root=settings.uploads_root,
            datasets_root=settings.datasets_root,
            exports_root=settings.exports_root,
            staging_root=settings.staging_root,
        ),
    }
    worker_config = WorkerConfig(
        url=settings.database_url, schema=settings.schema, agent_version=manifest.version
    )
    return Worker(worker_config, handlers, metrics=worker_metrics())


def main() -> int:
    try:
        settings = Settings.from_env(os.environ)
    except ConfigError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    tracing = None
    if settings.otlp_endpoint:
        tracing = configure_tracing(
            settings.otlp_endpoint, service_name="da-agent-worker", set_global=True
        )
    if settings.metrics_port is not None:
        # Prometheus scrapes this port on the internal network only (ADR 0044).
        serve(settings.metrics_port)
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    try:
        with connect(settings.database_url) as conn:
            migrate(conn)
            worker = build_worker(settings, os.environ, ledger_conn=conn)
            version = worker.config.agent_version
            print(f"worker {worker.worker_id} (agent {version}) waiting for jobs", flush=True)
            worker.run_forever(stop)
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    finally:
        if tracing is not None:
            tracing.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
