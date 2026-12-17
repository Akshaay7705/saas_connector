from datetime import datetime, timezone

import httpx
import pytest

from app.connectors.gitlab import GitLabConnector
from app.connectors.retry import RetryPolicy


@pytest.mark.asyncio
async def test_gitlab_uses_updated_after_and_follows_next_link() -> None:
    urls: list[str] = []
    page_one = [{
        "id": 91,
        "title": "Issue 91",
        "description": "Details",
        "state": "opened",
        "web_url": "https://gitlab.test/group/project/-/issues/4",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-02-01T00:00:00Z",
        "closed_at": None,
    }]

    async def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if len(urls) == 1:
            return httpx.Response(
                200,
                json=page_one,
                headers={"Link": '<https://gitlab.test/api/v4/projects/8/issues?page=2&per_page=100>; rel="next"'},
            )
        return httpx.Response(200, json=[])

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="https://gitlab.test")
    no_wait = RetryPolicy(sleep=lambda _: _no_sleep(), random_uniform=lambda low, high: low)
    connector = GitLabConnector("group/project", "test-token", "https://gitlab.test", client, no_wait)
    since = datetime(2026, 2, 1, tzinfo=timezone.utc)

    pages = [page async for page in connector.fetch_pages(since)]
    record = connector.map_record(pages[0][0])
    await client.aclose()

    assert len(pages) == 1
    assert record.source == "gitlab"
    assert record.external_id == "91"
    assert record.body == "Details"
    assert "updated_after=2026-02-01T00%3A00%3A00Z" in urls[0]
    assert urls[1] == "https://gitlab.test/api/v4/projects/8/issues?page=2&per_page=100"


async def _no_sleep() -> None:
    return None
