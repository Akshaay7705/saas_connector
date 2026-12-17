from datetime import datetime, timezone

import httpx
import pytest
import respx

from app.connectors.base import ConnectorError
from app.connectors.github import GitHubConnector


def issue(issue_id: int, *, pull_request: bool = False) -> dict[str, object]:
    raw: dict[str, object] = {
        "id": issue_id,
        "title": f"Issue {issue_id}",
        "body": "Description",
        "state": "open",
        "html_url": f"https://github.com/acme/widget/issues/{issue_id}",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-02-01T00:00:00Z",
        "closed_at": None,
    }
    if pull_request:
        raw["pull_request"] = {"url": "https://api.github.com/repos/acme/widget/pulls/2"}
    return raw


@pytest.mark.asyncio
async def test_follows_next_link_and_filters_pull_requests() -> None:
    first_url = "https://api.github.com/repos/acme/widget/issues"
    next_url = f"{first_url}?state=all&per_page=100&page=2"
    with respx.mock(assert_all_mocked=True) as router:
        calls = 0

        def page_response(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls == 2:
                return httpx.Response(200, json=[issue(3)])
            return httpx.Response(
                200,
                json=[issue(1), issue(2, pull_request=True)],
                headers={"Link": f'<{next_url}>; rel="next"'},
            )

        router.get(url__regex=r"https://api\.github\.com/repos/acme/widget/issues.*").mock(
            side_effect=page_response
        )
        client = httpx.AsyncClient(base_url="https://api.github.com")
        connector = GitHubConnector("acme/widget", "test-token", client=client)

        pages = [page async for page in connector.fetch_pages(None)]

        assert [[row["id"] for row in page] for page in pages] == [[1], [3]]
        assert router.calls.call_count == 2
        assert router.calls[0].request.url.params["state"] == "all"
        assert str(router.calls[1].request.url) == next_url, [
            str(call.request.url) for call in router.calls
        ]
        await client.aclose()


@pytest.mark.asyncio
async def test_since_is_sent_as_utc_timestamp() -> None:
    url = "https://api.github.com/repos/acme/widget/issues"
    with respx.mock(assert_all_mocked=True) as router:
        route = router.get(url__regex=r"https://api\.github\.com/repos/acme/widget/issues(?:\?.*)?").mock(
            return_value=httpx.Response(200, json=[])
        )
        client = httpx.AsyncClient(base_url="https://api.github.com")
        connector = GitHubConnector("acme/widget", "test-token", client=client)
        since = datetime(2026, 2, 1, 3, 0, tzinfo=timezone.utc)

        pages = [page async for page in connector.fetch_pages(since)]

        assert pages == []
        assert route.calls.last.request.url.params["since"] == "2026-02-01T03:00:00Z"
        await client.aclose()


@pytest.mark.asyncio
async def test_bad_credentials_fail_without_echoing_token() -> None:
    url = "https://api.github.com/repos/acme/widget"
    with respx.mock(assert_all_mocked=True) as router:
        router.get(url__regex=r"https://api\.github\.com/repos/acme/widget$").mock(
            return_value=httpx.Response(401, json={"message": "Bad credentials"})
        )
        client = httpx.AsyncClient(base_url="https://api.github.com")
        connector = GitHubConnector("acme/widget", "secret-token", client=client)

        with pytest.raises(ConnectorError, match="HTTP 401") as error:
            await connector.check_connection()

        assert "secret-token" not in str(error.value)
        await client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_check_connection_accepts_repository_access() -> None:
    respx.get("https://api.github.com/repos/acme/widget").mock(
        return_value=httpx.Response(200, json={"full_name": "acme/widget"})
    )
    connector = GitHubConnector("acme/widget", "test-token")

    await connector.check_connection()
    await connector.aclose()


@pytest.mark.asyncio
async def test_maps_github_issue_to_common_record_and_preserves_raw_json() -> None:
    connector = GitHubConnector("acme/widget", "test-token")
    raw = issue(7)

    record = connector.map_record(raw)

    assert record.source == "github"
    assert record.resource == "acme/widget"
    assert record.external_id == "7"
    assert record.title == "Issue 7"
    assert record.raw_json == raw
    await connector.aclose()
