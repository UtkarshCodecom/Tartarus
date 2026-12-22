"""Tests for GET /api/submissions/{id}."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_submission_repository, get_tool_result_repository
from app.main import app
from app.models import Submission, ToolResult

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def make_submission(**overrides: Any) -> Submission:
    data: dict[str, Any] = {
        "sha256": "c" * 64,
        "filename": "cat.png",
        "mime": "image/png",
        "size": 4,
        "created_at": NOW,
        "expires_at": NOW + timedelta(hours=24),
    }
    data.update(overrides)
    return Submission(**data)


class FakeSubmissions:
    def __init__(self, submission: Submission | None) -> None:
        self.submission = submission

    async def get(self, submission_id: str) -> Submission | None:
        if self.submission and self.submission.id == submission_id:
            return self.submission
        return None


class FakeResults:
    def __init__(self, results: list[ToolResult]) -> None:
        self.results = results

    async def list_for_submission(self, submission_id: str) -> list[ToolResult]:
        return self.results


@pytest.fixture
def client_for():
    def build(submission: Submission | None, results: list[ToolResult] | None = None):
        app.dependency_overrides[get_submission_repository] = lambda: FakeSubmissions(
            submission
        )
        app.dependency_overrides[get_tool_result_repository] = lambda: FakeResults(
            results or []
        )
        return TestClient(app)

    try:
        yield build
    finally:
        app.dependency_overrides.pop(get_submission_repository, None)
        app.dependency_overrides.pop(get_tool_result_repository, None)


def test_unknown_submission_is_404(client_for) -> None:
    assert client_for(None).get("/api/submissions/nope").status_code == 404


def test_expired_submission_is_410(client_for) -> None:
    submission = make_submission(status="expired")
    assert client_for(submission).get(f"/api/submissions/{submission.id}").status_code == 410


@pytest.mark.parametrize(
    ("stored", "shown"),
    [("queued", "queued"), ("running", "running"), ("completed", "done"), ("failed", "failed")],
)
def test_status_names(client_for, stored: str, shown: str) -> None:
    submission = make_submission(status=stored, progress=40)

    body = client_for(submission).get(f"/api/submissions/{submission.id}").json()

    assert body["status"] == shown
    assert body["progress"] == 40
    assert body["results"] == []


def test_finished_results_are_returned(client_for) -> None:
    submission = make_submission(status="running", progress=50)
    result = ToolResult(
        submission_id=submission.id,
        tool="file_info",
        status="ok",
        summary="image/png, 4 bytes",
        output={"text": "size: 4 bytes", "meta": {}},
        duration_ms=7,
    )

    body = client_for(submission, [result]).get(f"/api/submissions/{submission.id}").json()

    assert [r["tool"] for r in body["results"]] == ["file_info"]
    assert body["results"][0]["summary"] == "image/png, 4 bytes"


def test_response_never_leaks_the_password(client_for) -> None:
    submission = make_submission(encrypted_password="secret-token")

    text = client_for(submission).get(f"/api/submissions/{submission.id}").text

    assert "secret-token" not in text
    assert "encrypted_password" not in text


def test_failed_submission_shows_its_reason(client_for) -> None:
    submission = make_submission(status="failed", error="The uploaded image is missing")

    body = client_for(submission).get(f"/api/submissions/{submission.id}").json()

    assert body["error"] == "The uploaded image is missing"
