"""The background job that runs every analyzer for one submission."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from app.config import settings
from app.models import Submission, ToolResult
from app.workers.analyzers import (
    AnalysisContext,
    Analyzer,
    AnalyzerResult,
    load_analyzers,
)
from app.workers.sandbox import run_isolated

logger = logging.getLogger(__name__)

_STATUS_MAP = {
    "found": "ok",
    "nothing": "ok",
    "error": "error",
    "timeout": "error",
    "skipped": "skipped",
}


class SubmissionStore(Protocol):
    async def get(self, submission_id: str) -> Submission | None: ...
    async def set_status(self, submission_id: str, status: Any) -> bool: ...
    async def set_progress(self, submission_id: str, progress: int) -> bool: ...
    async def mark_failed(self, submission_id: str, error: str) -> bool: ...


class ResultStore(Protocol):
    async def add(self, result: ToolResult) -> ToolResult: ...
    async def list_for_submission(self, submission_id: str) -> list[ToolResult]: ...


def _tool_result(
    submission_id: str,
    analyzer: Analyzer,
    result: AnalyzerResult,
    started: float,
) -> ToolResult:
    return ToolResult(
        submission_id=submission_id,
        tool=analyzer.name,
        status=_STATUS_MAP[result.status],
        summary=(result.summary or analyzer.label)[:500],
        output={"text": result.output, "meta": result.meta},
        files=list(result.files),
        duration_ms=int((time.monotonic() - started) * 1000),
    )


def _skip_reason(analyzer: Analyzer, submission: Submission) -> str | None:
    if analyzer.supported_mimes and submission.mime not in analyzer.supported_mimes:
        return f"Does not support {submission.mime}"
    if analyzer.deep_only and not submission.options.get("deep"):
        return "Only runs in deep mode"
    return None


def _run_one(
    submission: Submission,
    analyzer: Analyzer,
    ctx: AnalysisContext,
    timeout: float,
) -> ToolResult:
    """Run one analyzer and always return a result, whatever it does."""
    started = time.monotonic()
    reason = _skip_reason(analyzer, submission)
    if reason:
        result = AnalyzerResult(status="skipped", summary=reason)
    else:
        limit = min(timeout, analyzer.timeout or timeout)
        outcome = run_isolated(analyzer.run, ctx, timeout=limit)
        if outcome.kind == "ok" and isinstance(outcome.value, AnalyzerResult):
            result = outcome.value
        elif outcome.kind == "ok":
            result = AnalyzerResult(
                status="error", summary="Tool returned an invalid result"
            )
        elif outcome.kind == "timeout":
            result = AnalyzerResult(status="timeout", summary=outcome.message)
        else:
            result = AnalyzerResult(status="error", summary=outcome.message)
    return _tool_result(submission.id, analyzer, result, started)


def _password_for(submission: Submission) -> str | None:
    if not submission.encrypted_password:
        return None
    from app.services.passwords import decrypt_password

    try:
        return decrypt_password(submission.encrypted_password)
    except Exception:  # noqa: BLE001 - a bad key must not stop the other tools
        logger.warning("Could not decrypt the password for %s", submission.id)
        return None


async def run_analysis(
    submission_id: str,
    submissions: SubmissionStore,
    results: ResultStore,
    analyzers: Sequence[Analyzer],
    *,
    upload_dir: str | Path,
    tool_timeout: float,
    job_timeout: float,
) -> None:
    """Run every analyzer and save a result as each one finishes.

    One analyzer failing, crashing or timing out only affects its own
    result. The job fails only when it cannot do its own work, for
    example when the image file is gone.
    """
    started = time.monotonic()
    submission = await submissions.get(submission_id)
    if submission is None:
        logger.warning("Submission %s no longer exists, skipping", submission_id)
        return
    if submission.status in ("completed", "expired"):
        return  # a retried job must not redo finished work

    await submissions.set_status(submission_id, "running")

    image_path = Path(upload_dir) / f"{submission.sha256}.bin"
    if not image_path.is_file():
        await submissions.mark_failed(submission_id, "The uploaded image is missing")
        return

    ctx = AnalysisContext(
        image_path=image_path,
        mime=submission.mime,
        deep=bool(submission.options.get("deep")),
        password=_password_for(submission),
    )

    # After a retry, keep the results that were already saved.
    already_done = {r.tool for r in await results.list_for_submission(submission_id)}
    total = len(analyzers)
    finished = sum(1 for a in analyzers if a.name in already_done)

    for analyzer in analyzers:
        if analyzer.name in already_done:
            continue
        remaining = job_timeout - (time.monotonic() - started)
        if remaining <= 0:
            result = ToolResult(
                submission_id=submission_id,
                tool=analyzer.name,
                status="skipped",
                summary="Skipped: the job time limit was reached",
                duration_ms=0,
            )
        else:
            # Called directly, not in a thread: the tool runs in a forked
            # child, and forking from a helper thread of a multi-threaded
            # process can deadlock. Nothing else needs this event loop
            # while a tool runs.
            result = _run_one(
                submission, analyzer, ctx, min(tool_timeout, remaining)
            )
        await results.add(result)
        finished += 1
        await submissions.set_progress(submission_id, finished * 100 // total)

    await submissions.set_progress(submission_id, 100)
    await submissions.set_status(submission_id, "completed")


async def _run_with_database(submission_id: str) -> None:
    from pymongo import AsyncMongoClient

    from app.db.repository import SubmissionRepository, ToolResultRepository

    # The shared API client belongs to the API's event loop. A job gets
    # its own client and closes it when it is done.
    client = AsyncMongoClient(
        settings.mongodb_url, serverSelectionTimeoutMS=5000, tz_aware=True
    )
    try:
        database = client[settings.mongodb_database]
        await run_analysis(
            submission_id,
            SubmissionRepository(database),
            ToolResultRepository(database),
            load_analyzers(),
            upload_dir=settings.upload_dir,
            tool_timeout=settings.analysis_tool_timeout,
            job_timeout=settings.analysis_job_timeout,
        )
    finally:
        await client.close()


def analyze_submission(submission_id: str) -> None:
    """RQ entry point: ``rq worker default`` calls this by its dotted name."""
    asyncio.run(_run_with_database(submission_id))


def on_job_failure(job: Any, connection: Any, type_: Any, value: Any, traceback: Any) -> None:
    """RQ calls this when the job itself fails or is killed by RQ's limit."""
    submission_id = job.args[0] if job.args else None
    if not submission_id:
        return

    async def mark() -> None:
        from pymongo import AsyncMongoClient

        from app.db.repository import SubmissionRepository

        client = AsyncMongoClient(
            settings.mongodb_url, serverSelectionTimeoutMS=5000, tz_aware=True
        )
        try:
            repository = SubmissionRepository(client[settings.mongodb_database])
            await repository.mark_failed(submission_id, f"{type_.__name__}: {value}")
        finally:
            await client.close()

    try:
        asyncio.run(mark())
    except Exception:
        logger.exception("Could not mark %s as failed", submission_id)
