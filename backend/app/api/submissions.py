"""Read the status and results of a submission."""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.deps import get_submission_repository, get_tool_result_repository
from app.db.repository import SubmissionRepository, ToolResultRepository
from app.models import SubmissionStatus, ToolResult

router = APIRouter(tags=["submissions"])

PublicStatus = Literal["queued", "running", "done", "failed"]

# The database calls a finished job "completed". The API calls it "done".
_PUBLIC_STATUS: dict[SubmissionStatus, PublicStatus] = {
    "queued": "queued",
    "running": "running",
    "completed": "done",
    "failed": "failed",
}


class SubmissionView(BaseModel):
    id: str
    status: PublicStatus
    progress: int
    filename: str
    created_at: datetime
    expires_at: datetime
    error: str | None
    results: list[ToolResult]


@router.get("/submissions/{submission_id}", response_model=SubmissionView)
async def read_submission(
    submission_id: str,
    submissions: Annotated[SubmissionRepository, Depends(get_submission_repository)],
    tool_results: Annotated[ToolResultRepository, Depends(get_tool_result_repository)],
) -> Any:
    submission = await submissions.get(submission_id)
    if submission is None:
        raise HTTPException(status_code=404, detail="Submission not found")
    if submission.status == "expired":
        raise HTTPException(status_code=410, detail="Submission expired")

    return SubmissionView(
        id=submission.id,
        status=_PUBLIC_STATUS[submission.status],
        progress=submission.progress,
        filename=submission.filename,
        created_at=submission.created_at,
        expires_at=submission.expires_at,
        error=submission.error,
        results=await tool_results.list_for_submission(submission.id),
    )
