"""Putting analysis jobs on the Redis queue (RQ)."""

from __future__ import annotations

from functools import lru_cache

from redis import Redis
from rq import Queue
from rq.job import Job

from app.config import settings

QUEUE_NAME = "default"  # the Docker worker runs `rq worker default`
JOB_FUNCTION = "app.workers.jobs.analyze_submission"
FAILURE_CALLBACK = "app.workers.jobs.on_job_failure"
# RQ's own limit is only a backstop. The job enforces the real limit
# itself, so it can save partial results before RQ would kill it.
_RQ_BACKSTOP_SECONDS = 30
_FAILED_JOB_TTL_SECONDS = 24 * 60 * 60


@lru_cache(maxsize=1)
def get_queue() -> Queue:
    """Return the shared queue. Redis connects lazily, on first use."""
    return Queue(QUEUE_NAME, connection=Redis.from_url(settings.redis_url))


def enqueue_analysis(submission_id: str, queue: Queue | None = None) -> Job:
    """Queue the analysis of one submission.

    The job is given by its dotted name, so the API never imports the
    worker code.
    """
    queue = queue or get_queue()
    return queue.enqueue(
        JOB_FUNCTION,
        submission_id,
        job_id=f"analyze-{submission_id}",
        job_timeout=settings.analysis_job_timeout + _RQ_BACKSTOP_SECONDS,
        result_ttl=0,
        failure_ttl=_FAILED_JOB_TTL_SECONDS,
        on_failure=FAILURE_CALLBACK,
    )
