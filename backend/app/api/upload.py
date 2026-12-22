"""Secure image upload endpoint."""

import contextlib
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from filelock import AsyncFileLock
from pymongo.errors import PyMongoError
from redis.exceptions import RedisError
from rq import Queue

from app.api.deps import get_job_queue, get_submission_repository
from app.config import settings
from app.db.repository import SubmissionRepository
from app.models import Submission
from app.services.passwords import protect_password
from app.services.storage import (
    UnsupportedImage,
    UploadTooLarge,
    publish_image,
    safe_filename,
    stage_image,
)
from app.workers.queue import enqueue_analysis

router = APIRouter(tags=["uploads"])
logger = logging.getLogger(__name__)


@router.post("/upload")
async def upload_image(
    file: Annotated[UploadFile, File()],
    repository: Annotated[SubmissionRepository, Depends(get_submission_repository)],
    queue: Annotated[Queue, Depends(get_job_queue)],
    password: Annotated[str | None, Form()] = None,
    deep: Annotated[bool, Form()] = False,
):
    # Validate filenames before writing any file to disk.
    filename = safe_filename(file.filename)
    encrypted_password = None
    password_fingerprint = None

    if password:
        try:
            encrypted_password, password_fingerprint = protect_password(password)
        except ValueError:
            await file.close()
            raise HTTPException(
                status_code=503,
                detail="Password protection is not configured",
            ) from None

    # Hash and validate outside of the lock: unrelated files can stream in
    # parallel. The temporary file stays private until publication.
    try:
        staged = await stage_image(
            file, settings.upload_dir, settings.max_upload_size
        )
    except UploadTooLarge:
        raise HTTPException(
            status_code=413, detail="File exceeds maximum upload size"
        ) from None
    except UnsupportedImage:
        raise HTTPException(
            status_code=415, detail="Unsupported image format"
        ) from None
    finally:
        await file.close()

    try:
        lock_directory = Path(settings.upload_dir) / ".locks"
        lock_directory.mkdir(parents=True, exist_ok=True)

        # All writes and reference checks for this SHA share one lock,
        # including the periodic orphan-file reconciler.
        async with AsyncFileLock(
            str(lock_directory / f"{staged.sha256}.lock")
        ):
            stored = await publish_image(staged)
            now = datetime.now(UTC)
            submission = Submission(
                sha256=stored.sha256,
                filename=filename,
                mime=stored.mime,
                size=stored.size,
                created_at=now,
                expires_at=now + timedelta(hours=24),
                options={
                    "deep": deep,
                    "password_fingerprint": password_fingerprint,
                },
                encrypted_password=encrypted_password,
            )

            try:
                existing = await repository.add(submission)
            except PyMongoError:
                if stored.created:
                    try:
                        if not await repository.has_image_reference(
                            stored.sha256
                        ):
                            stored.path.unlink(missing_ok=True)
                    except (PyMongoError, OSError):
                        # Do not delete on an ambiguous DB outcome. A
                        # startup/periodic reconciler will retry safely.
                        logger.warning(
                            "Upload cleanup deferred for sha256 %s",
                            stored.sha256,
                        )
                raise HTTPException(
                    status_code=503, detail="Unable to save submission"
                ) from None

            if existing.id == submission.id:
                # A new submission. An existing one is already queued or done.
                try:
                    await run_in_threadpool(enqueue_analysis, existing.id, queue)
                except RedisError:
                    logger.exception("Could not queue submission %s", existing.id)
                    with contextlib.suppress(PyMongoError):
                        await repository.mark_failed(
                            existing.id, "The analysis could not be queued"
                        )
                    raise HTTPException(
                        status_code=503, detail="Unable to queue analysis"
                    ) from None

            return {
                "submission_id": existing.id,
                "sha256": existing.sha256,
                "status": existing.status,
            }
    finally:
        staged.temp_path.unlink(missing_ok=True)
