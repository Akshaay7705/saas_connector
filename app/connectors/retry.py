import asyncio
import random
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Awaitable, Callable

import httpx

from app.connectors.base import ConnectorError


Sleep = Callable[[float], Awaitable[None]]


class RetryPolicy:
    """Small retry loop for transient HTTP failures and provider throttling."""

    def __init__(
        self,
        max_attempts: int = 5,
        base_delay: float = 0.5,
        max_delay: float = 30.0,
        sleep: Sleep = asyncio.sleep,
        random_uniform: Callable[[float, float], float] = random.uniform,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least one")
        if base_delay < 0 or max_delay < 0:
            raise ValueError("retry delays cannot be negative")
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.sleep = sleep
        self.random_uniform = random_uniform

    async def request(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        provider: str,
        **kwargs: Any,
    ) -> httpx.Response:
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = await client.request(method, url, **kwargs)
            except httpx.TimeoutException as exc:
                if attempt == self.max_attempts:
                    raise ConnectorError(f"{provider} request timed out after {attempt} attempts") from exc
                await self.sleep(self._backoff(attempt))
                continue

            if response.status_code == 401:
                raise ConnectorError(f"{provider} authentication failed (HTTP 401)")

            retryable = response.status_code == 429 or response.status_code >= 500
            if provider == "GitHub" and response.status_code == 403:
                retryable = self._github_rate_limited(response)

            if not retryable:
                if response.is_error:
                    raise ConnectorError(f"{provider} API request failed with HTTP {response.status_code}")
                return response

            if attempt == self.max_attempts:
                raise ConnectorError(
                    f"{provider} API request failed with HTTP {response.status_code} after {attempt} attempts"
                )

            server_delay = self._server_delay(response.headers)
            if (
                provider == "GitHub"
                and response.status_code == 403
                and server_delay is None
                and response.headers.get("x-ratelimit-remaining") != "0"
            ):
                # GitHub asks clients to wait at least a minute for a secondary
                # limit when the response gives no Retry-After or reset value.
                server_delay = 60.0
            delay = max(server_delay or 0.0, self._backoff(attempt))
            await self.sleep(delay)

        raise AssertionError("retry loop ended unexpectedly")

    def _backoff(self, attempt: int) -> float:
        ceiling = min(self.max_delay, self.base_delay * (2 ** (attempt - 1)))
        return self.random_uniform(0.0, ceiling)

    @staticmethod
    def _github_rate_limited(response: httpx.Response) -> bool:
        if response.headers.get("x-ratelimit-remaining") == "0":
            return True
        if response.headers.get("retry-after"):
            return True
        try:
            message = response.json().get("message", "")
        except (ValueError, AttributeError):
            message = ""
        return isinstance(message, str) and "rate limit" in message.lower()

    @staticmethod
    def _server_delay(headers: httpx.Headers) -> float | None:
        retry_after = headers.get("retry-after")
        if retry_after:
            try:
                return max(0.0, float(retry_after))
            except ValueError:
                try:
                    retry_at = parsedate_to_datetime(retry_after)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=timezone.utc)
                    return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
                except (TypeError, ValueError, OverflowError):
                    pass

        # GitHub uses X-RateLimit-Reset; GitLab commonly uses RateLimit-Reset.
        for header in ("x-ratelimit-reset", "ratelimit-reset"):
            value = headers.get(header)
            if value:
                try:
                    return max(0.0, float(value) - datetime.now(timezone.utc).timestamp())
                except ValueError:
                    continue
        reset_time = headers.get("ratelimit-resettime")
        if reset_time:
            try:
                reset_at = parsedate_to_datetime(reset_time)
                if reset_at.tzinfo is None:
                    reset_at = reset_at.replace(tzinfo=timezone.utc)
                return max(0.0, (reset_at - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
        return None
