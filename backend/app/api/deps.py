"""FastAPI dependencies for database access.

Routes ask for a repository instead of a collection:

    @router.get("/submissions/{submission_id}")
    async def read_submission(
        submission_id: str,
        repository: SubmissionRepository = Depends(get_submission_repository),
    ):
        return await repository.get(submission_id)
"""

from rq import Queue

from app.db.client import get_database
from app.db.repository import SubmissionRepository, ToolResultRepository
from app.workers.queue import get_queue


def get_submission_repository() -> SubmissionRepository:
    """Return a submission repository bound to the shared database."""
    return SubmissionRepository(get_database())


def get_tool_result_repository() -> ToolResultRepository:
    """Return a tool result repository bound to the shared database."""
    return ToolResultRepository(get_database())


def get_job_queue() -> Queue:
    """Return the Redis queue that analysis jobs are put on."""
    return get_queue()
