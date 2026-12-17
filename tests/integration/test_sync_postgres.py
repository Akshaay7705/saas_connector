from datetime import datetime, timezone

import httpx
import pytest
import respx
from sqlalchemy import func, select

from app.connectors.github import GitHubConnector
from app.connectors.retry import RetryPolicy
from app.db.models import Record, SyncCursor, SyncRun


def issue(issue_id: int, title: str, updated: str) -> dict:
    return {
        "id": issue_id,
        "title": title,
        "body": "body",
        "state": "open",
        "html_url": f"https://github.com/acme/widget/issues/{issue_id}",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": updated,
        "closed_at": None,
    }


def make_run(sessions, run_id: str) -> None:
    with sessions.begin() as session:
        session.add(
            SyncRun(
                id=run_id,
                source="github",
                resource="acme/widget",
                status="running",
                records_fetched=0,
                records_written=0,
                started_at=datetime.now(timezone.utc),
            )
        )


def install_github_factory(monkeypatch):
    import app.services.sync_engine as sync_engine

    policy = RetryPolicy(max_attempts=1, sleep=_no_sleep, random_uniform=lambda low, high: low)
    monkeypatch.setattr(
        sync_engine,
        "create_connector",
        lambda source: GitHubConnector("acme/widget", "test-token", retry_policy=policy),
    )


async def _no_sleep(delay: float) -> None:
    return None


@pytest.mark.asyncio
@respx.mock
async def test_rerun_upserts_updated_records_without_duplicates(postgres_db, monkeypatch) -> None:
    from app.services.sync_engine import run_sync

    install_github_factory(monkeypatch)
    repo_url = "https://api.github.com/repos/acme/widget"
    issues_url = "https://api.github.com/repos/acme/widget/issues"
    respx.get(repo_url).mock(return_value=httpx.Response(200, json={"full_name": "acme/widget"}))
    versions = [issue(5, "Original", "2026-02-01T00:00:00Z"), issue(5, "Updated", "2026-03-01T00:00:00Z")]
    issue_route = respx.get(url__regex=r"https://api\.github\.com/repos/acme/widget/issues.*").mock(
        side_effect=lambda request: httpx.Response(200, json=[versions.pop(0)])
    )
    make_run(postgres_db, "run-one")
    await run_sync("run-one", "github", "acme/widget")
    make_run(postgres_db, "run-two")
    await run_sync("run-two", "github", "acme/widget")

    with postgres_db() as session:
        assert session.scalar(select(func.count()).select_from(Record)) == 1
        saved = session.scalar(select(Record))
        assert saved.title == "Updated"
        assert saved.raw_json["title"] == "Updated"
        assert session.get(SyncCursor, ("github", "acme/widget")) is not None
        assert session.get(SyncRun, "run-one").status == "succeeded"
        assert session.get(SyncRun, "run-two").records_written == 1
    assert issue_route.call_count == 2


@pytest.mark.asyncio
@respx.mock
async def test_mid_sync_failure_keeps_cursor_and_successful_resume_is_idempotent(postgres_db, monkeypatch) -> None:
    from app.services.sync_engine import run_sync

    install_github_factory(monkeypatch)
    respx.get("https://api.github.com/repos/acme/widget").mock(
        return_value=httpx.Response(200, json={"full_name": "acme/widget"})
    )
    first = issue(8, "First page", "2026-04-01T00:00:00Z")
    second = issue(9, "Second page", "2026-04-02T00:00:00Z")
    page_calls = 0

    def pages(request: httpx.Request) -> httpx.Response:
        nonlocal page_calls
        page_calls += 1
        if page_calls == 1 or page_calls == 3:
            return httpx.Response(
                200,
                json=[first],
                headers={"Link": '<https://api.github.com/repos/acme/widget/issues?page=2>; rel="next"'},
            )
        if page_calls == 2:
            return httpx.Response(500)
        return httpx.Response(200, json=[second])

    route = respx.get(url__regex=r"https://api\.github\.com/repos/acme/widget/issues.*").mock(
        side_effect=pages
    )
    make_run(postgres_db, "broken")
    await run_sync("broken", "github", "acme/widget")
    with postgres_db() as session:
        assert session.get(SyncRun, "broken").status == "failed"
        assert session.get(SyncCursor, ("github", "acme/widget")) is None
        assert session.scalar(select(func.count()).select_from(Record)) == 1

    make_run(postgres_db, "resume")
    await run_sync("resume", "github", "acme/widget")
    with postgres_db() as session:
        assert session.get(SyncRun, "resume").status == "succeeded"
        assert session.get(SyncCursor, ("github", "acme/widget")) is not None
        assert session.scalar(select(func.count()).select_from(Record)) == 2
    assert route.call_count == 4
