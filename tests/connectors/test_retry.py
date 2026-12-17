import httpx
import pytest
import respx
from datetime import datetime, timezone

from app.connectors.base import ConnectorError
from app.connectors.retry import RetryPolicy


def policy(delays: list[float], attempts: int = 3) -> RetryPolicy:
    async def sleep(delay: float) -> None:
        delays.append(delay)

    return RetryPolicy(
        max_attempts=attempts,
        base_delay=1,
        max_delay=10,
        sleep=sleep,
        random_uniform=lambda low, high: low,
    )


@pytest.mark.asyncio
@respx.mock
async def test_retries_429_and_honors_retry_after() -> None:
    route = respx.get("https://example.test/resource").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "4"}),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    delays: list[float] = []
    async with httpx.AsyncClient() as client:
        response = await policy(delays).request(client, "GET", "https://example.test/resource", "GitLab")

    assert response.status_code == 200
    assert route.call_count == 2
    assert delays == [4.0]


@pytest.mark.asyncio
@respx.mock
async def test_retries_github_rate_limit_403_but_not_generic_403() -> None:
    route = respx.get("https://example.test/github").mock(
        side_effect=[
            httpx.Response(403, json={"message": "API rate limit exceeded"}),
            httpx.Response(200),
        ]
    )
    delays: list[float] = []
    async with httpx.AsyncClient() as client:
        response = await policy(delays).request(client, "GET", "https://example.test/github", "GitHub")
    assert response.status_code == 200
    assert route.call_count == 2

    respx.reset()
    route = respx.get("https://example.test/github").mock(return_value=httpx.Response(403))
    async with httpx.AsyncClient() as client:
        with pytest.raises(ConnectorError, match="HTTP 403"):
            await policy(delays).request(client, "GET", "https://example.test/github", "GitHub")
    assert route.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_retry_exhaustion_stops_after_maximum_attempts() -> None:
    route = respx.get("https://example.test/flaky").mock(return_value=httpx.Response(503))
    delays: list[float] = []
    async with httpx.AsyncClient() as client:
        with pytest.raises(ConnectorError, match="after 3 attempts"):
            await policy(delays, attempts=3).request(client, "GET", "https://example.test/flaky", "GitLab")
    assert route.call_count == 3
    assert len(delays) == 2


@pytest.mark.asyncio
@respx.mock
async def test_authentication_failure_is_not_retried() -> None:
    route = respx.get("https://example.test/auth").mock(return_value=httpx.Response(401))
    delays: list[float] = []
    async with httpx.AsyncClient() as client:
        with pytest.raises(ConnectorError, match="authentication failed"):
            await policy(delays).request(client, "GET", "https://example.test/auth", "GitHub")
    assert route.call_count == 1
    assert delays == []


@pytest.mark.asyncio
@respx.mock
async def test_retries_timeouts() -> None:
    route = respx.get("https://example.test/timeout").mock(
        side_effect=[httpx.ReadTimeout("read timed out"), httpx.Response(200)]
    )
    delays: list[float] = []
    async with httpx.AsyncClient() as client:
        response = await policy(delays).request(client, "GET", "https://example.test/timeout", "GitHub")
    assert response.status_code == 200
    assert route.call_count == 2


def test_reads_provider_reset_headers() -> None:
    policy = RetryPolicy()
    reset_epoch = str(datetime.now(timezone.utc).timestamp() + 3)
    delay = policy._server_delay(httpx.Headers({"X-RateLimit-Reset": reset_epoch}))
    assert delay is not None and 2.0 < delay <= 3.1

    reset_date = (datetime.now(timezone.utc).replace(microsecond=0)).strftime("%a, %d %b %Y %H:%M:%S GMT")
    delay = policy._server_delay(httpx.Headers({"RateLimit-ResetTime": reset_date}))
    assert delay is not None and delay < 1.0
