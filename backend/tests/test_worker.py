"""Tests for the sandbox, the queue helper and the analysis job."""

import asyncio
import os
import signal
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from rq.utils import import_attribute

from app.config import settings
from app.models import Submission, ToolResult
from app.workers import jobs
from app.workers.analyzers import (
    AnalysisContext,
    AnalyzerResult,
    FileInfoAnalyzer,
)
from app.workers.queue import (
    FAILURE_CALLBACK,
    JOB_FUNCTION,
    enqueue_analysis,
)
from app.workers.sandbox import run_isolated

SHA = "b" * 64
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


# --- the sandbox ---------------------------------------------------------


def test_sandbox_returns_the_value() -> None:
    outcome = run_isolated(lambda a, b: a + b, 2, 3, timeout=5)
    assert (outcome.kind, outcome.value) == ("ok", 5)


def test_sandbox_reports_an_exception() -> None:
    def boom() -> None:
        raise ValueError("bad pixel")

    outcome = run_isolated(boom, timeout=5)
    assert outcome.kind == "error"
    assert "ValueError: bad pixel" in outcome.message


def test_sandbox_kills_a_tool_that_runs_too_long() -> None:
    started = time.monotonic()
    outcome = run_isolated(time.sleep, 30, timeout=0.3)
    assert outcome.kind == "timeout"
    assert time.monotonic() - started < 5


def test_sandbox_survives_a_hard_crash() -> None:
    outcome = run_isolated(lambda: os.kill(os.getpid(), signal.SIGKILL), timeout=5)
    assert outcome.kind == "crashed"
    assert "signal" in outcome.message


def test_sandbox_rejects_a_bad_timeout() -> None:
    with pytest.raises(ValueError):
        run_isolated(len, "x", timeout=0)


# --- the queue helper ----------------------------------------------------


class FakeQueue:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def enqueue(self, func: str, *args: Any, **kwargs: Any) -> str:
        self.calls.append((func, args, kwargs))
        return "job"


def test_enqueue_uses_names_rq_can_import() -> None:
    queue = FakeQueue()

    enqueue_analysis("abc", queue)  # type: ignore[arg-type]

    func, args, kwargs = queue.calls[0]
    assert func == JOB_FUNCTION and args == ("abc",)
    assert callable(import_attribute(JOB_FUNCTION))
    assert callable(import_attribute(FAILURE_CALLBACK))
    assert kwargs["on_failure"] == FAILURE_CALLBACK
    # RQ's limit is only a backstop, so it must be later than ours.
    assert kwargs["job_timeout"] > settings.analysis_job_timeout


# --- the job -------------------------------------------------------------


class FakeSubmissions:
    def __init__(self, submission: Submission | None) -> None:
        self.submission = submission
        self.statuses: list[str] = []
        self.progress: list[int] = []
        self.failed: str | None = None

    async def get(self, submission_id: str) -> Submission | None:
        return self.submission

    async def set_status(self, submission_id: str, status: Any) -> bool:
        self.statuses.append(status)
        assert self.submission is not None
        self.submission.status = status
        return True

    async def set_progress(self, submission_id: str, progress: int) -> bool:
        self.progress.append(progress)
        return True

    async def mark_failed(self, submission_id: str, error: str) -> bool:
        self.failed = error
        self.statuses.append("failed")
        return True


class FakeResults:
    def __init__(self, saved: list[ToolResult] | None = None) -> None:
        self.saved = list(saved or [])

    async def add(self, result: ToolResult) -> ToolResult:
        self.saved.append(result)
        return result

    async def list_for_submission(self, submission_id: str) -> list[ToolResult]:
        return list(self.saved)


class Tool:
    label = "Tool"
    supported_mimes: tuple[str, ...] = ()
    needs_password = False
    deep_only = False
    timeout: float | None = None

    def __init__(self, name: str, action: Any = None) -> None:
        self.name = name
        self.action = action

    def run(self, ctx: AnalysisContext) -> AnalyzerResult:
        if self.action:
            self.action()
        return AnalyzerResult(status="found", summary=f"{self.name} done")


def make_submission(**overrides: Any) -> Submission:
    data: dict[str, Any] = {
        "sha256": SHA,
        "filename": "cat.png",
        "mime": "image/png",
        "size": 4,
        "created_at": NOW,
        "expires_at": NOW + timedelta(hours=24),
        "options": {"deep": False},
    }
    data.update(overrides)
    return Submission(**data)


def run_job(
    tmp_path: Any,
    analyzers: list[Any],
    *,
    submission: Submission | None = None,
    saved: list[ToolResult] | None = None,
    image: bool = True,
    tool_timeout: float = 5,
    job_timeout: float = 30,
) -> tuple[FakeSubmissions, FakeResults]:
    submission = submission or make_submission()
    if image:
        (tmp_path / f"{submission.sha256}.bin").write_bytes(b"data")
    submissions = FakeSubmissions(submission)
    results = FakeResults(saved)
    asyncio.run(
        jobs.run_analysis(
            submission.id,
            submissions,
            results,
            analyzers,
            upload_dir=tmp_path,
            tool_timeout=tool_timeout,
            job_timeout=job_timeout,
        )
    )
    return submissions, results


def by_tool(results: FakeResults) -> dict[str, ToolResult]:
    return {r.tool: r for r in results.saved}


def boom() -> None:
    raise RuntimeError("tool exploded")


def test_status_moves_from_running_to_completed(tmp_path) -> None:
    submissions, results = run_job(tmp_path, [Tool("one"), Tool("two")])

    assert submissions.statuses == ["running", "completed"]
    assert submissions.progress == [50, 100, 100]
    assert [r.tool for r in results.saved] == ["one", "two"]
    assert all(r.status == "ok" for r in results.saved)


def test_one_analyzer_raising_keeps_the_other_results(tmp_path) -> None:
    submissions, results = run_job(
        tmp_path, [Tool("first"), Tool("bad", boom), Tool("last")]
    )

    saved = by_tool(results)
    assert saved["bad"].status == "error"
    assert "tool exploded" in saved["bad"].summary
    assert saved["first"].status == saved["last"].status == "ok"
    assert submissions.statuses[-1] == "completed"


def test_one_analyzer_crashing_hard_keeps_the_other_results(tmp_path) -> None:
    crash = Tool("crash", lambda: os.kill(os.getpid(), signal.SIGKILL))

    submissions, results = run_job(tmp_path, [crash, Tool("after")])

    saved = by_tool(results)
    assert saved["crash"].status == "error"
    assert saved["after"].status == "ok"
    assert submissions.statuses[-1] == "completed"


def test_slow_analyzer_times_out_without_stopping_the_job(tmp_path) -> None:
    slow = Tool("slow", lambda: time.sleep(30))

    submissions, results = run_job(
        tmp_path, [slow, Tool("after")], tool_timeout=0.3
    )

    saved = by_tool(results)
    assert saved["slow"].status == "error"
    assert "Timed out" in saved["slow"].summary
    assert saved["after"].status == "ok"
    assert submissions.statuses[-1] == "completed"


def test_analyzer_can_ask_for_a_shorter_timeout(tmp_path) -> None:
    tool = Tool("impatient", lambda: time.sleep(30))
    tool.timeout = 0.3

    _, results = run_job(tmp_path, [tool], tool_timeout=20)

    assert "Timed out after 0.3s" in by_tool(results)["impatient"].summary


def test_job_time_limit_skips_the_rest(tmp_path) -> None:
    slow = Tool("slow", lambda: time.sleep(30))

    submissions, results = run_job(
        tmp_path, [slow, Tool("late")], tool_timeout=20, job_timeout=0.4
    )

    saved = by_tool(results)
    assert saved["slow"].status == "error"
    assert saved["late"].status == "skipped"
    assert "time limit" in saved["late"].summary
    assert submissions.statuses[-1] == "completed"


def test_tools_are_skipped_for_the_wrong_mime_or_without_deep(tmp_path) -> None:
    jpeg_only = Tool("jpeg_only")
    jpeg_only.supported_mimes = ("image/jpeg",)
    deep = Tool("deep")
    deep.deep_only = True

    _, results = run_job(tmp_path, [jpeg_only, deep, Tool("always")])

    saved = by_tool(results)
    assert saved["jpeg_only"].status == "skipped"
    assert saved["deep"].status == "skipped"
    assert saved["always"].status == "ok"


def test_deep_only_tools_run_when_deep_is_on(tmp_path) -> None:
    deep = Tool("deep")
    deep.deep_only = True

    _, results = run_job(
        tmp_path, [deep], submission=make_submission(options={"deep": True})
    )

    assert by_tool(results)["deep"].status == "ok"


def test_missing_image_fails_the_job(tmp_path) -> None:
    submissions, results = run_job(tmp_path, [Tool("one")], image=False)

    assert submissions.statuses == ["running", "failed"]
    assert submissions.failed == "The uploaded image is missing"
    assert results.saved == []


def test_retry_keeps_saved_results_and_does_not_rerun_them(tmp_path) -> None:
    submission = make_submission()
    earlier = ToolResult(
        submission_id=submission.id,
        tool="one",
        status="ok",
        summary="saved before the crash",
        duration_ms=1,
    )

    def must_not_run() -> None:
        raise AssertionError("already done")

    submissions, results = run_job(
        tmp_path,
        [Tool("one", must_not_run), Tool("two")],
        submission=submission,
        saved=[earlier],
    )

    assert [r.tool for r in results.saved] == ["one", "two"]
    assert results.saved[0].summary == "saved before the crash"
    assert submissions.progress == [100, 100]


def test_finished_submission_is_left_alone(tmp_path) -> None:
    submission = make_submission(status="completed")

    submissions, results = run_job(tmp_path, [Tool("one")], submission=submission)

    assert submissions.statuses == [] and results.saved == []


def test_missing_submission_is_ignored(tmp_path) -> None:
    submissions = FakeSubmissions(None)
    asyncio.run(
        jobs.run_analysis(
            "gone", submissions, FakeResults(), [Tool("one")],
            upload_dir=tmp_path, tool_timeout=5, job_timeout=30,
        )
    )
    assert submissions.statuses == []


def test_no_analyzers_still_completes(tmp_path) -> None:
    submissions, _ = run_job(tmp_path, [])

    assert submissions.statuses == ["running", "completed"]
    assert submissions.progress == [100]


def test_placeholder_file_info_analyzer(tmp_path) -> None:
    _, results = run_job(tmp_path, [FileInfoAnalyzer()])

    saved = by_tool(results)["file_info"]
    assert saved.status == "ok"
    assert saved.summary == "image/png, 4 bytes"


def test_failure_callback_marks_the_submission_failed(monkeypatch) -> None:
    marked: dict[str, str] = {}

    class FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __getitem__(self, name: str) -> str:
            return name

        async def close(self) -> None:
            pass

    class FakeRepository:
        def __init__(self, database: Any) -> None:
            pass

        async def mark_failed(self, submission_id: str, error: str) -> bool:
            marked[submission_id] = error
            return True

    monkeypatch.setattr("pymongo.AsyncMongoClient", FakeClient)
    monkeypatch.setattr("app.db.repository.SubmissionRepository", FakeRepository)
    job = SimpleNamespace(args=("sub-1",))

    jobs.on_job_failure(job, None, RuntimeError, RuntimeError("redis lost"), None)

    assert marked == {"sub-1": "RuntimeError: redis lost"}
