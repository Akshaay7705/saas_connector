from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any

import httpx

from app.connectors.base import CommonRecord, ConnectorError
from app.connectors.pagination import next_page_url
from app.connectors.retry import RetryPolicy


class GitHubConnector:
    source = "github"
    api_url = "https://api.github.com"

    def __init__(
        self,
        repository: str,
        token: str,
        client: httpx.AsyncClient | None = None,
        retry_policy: RetryPolicy | None = None,
    ) -> None:
        if "/" not in repository or repository.startswith("/") or repository.endswith("/"):
            raise ValueError("repository must be in owner/name format")
        self.resource = repository
        self._retry = retry_policy or RetryPolicy()
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self.api_url,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=30.0,
        )

    @classmethod
    def from_env(cls, client: httpx.AsyncClient | None = None) -> "GitHubConnector":
        """Read the single configured repository and token without logging them."""
        import os

        repository = os.environ.get("GITHUB_REPOSITORY")
        token = os.environ.get("GITHUB_TOKEN")
        if not repository or not token:
            raise ValueError("GITHUB_REPOSITORY and GITHUB_TOKEN must be set")
        return cls(repository=repository, token=token, client=client)

    async def check_connection(self) -> None:
        await self._retry.request(self._client, "GET", f"/repos/{self.resource}", "GitHub")

    async def fetch_pages(
        self, since: datetime | None
    ) -> AsyncIterator[list[dict[str, Any]]]:
        url = f"/repos/{self.resource}/issues"
        params: dict[str, str | int] | None = {
            "state": "all",
            "sort": "updated",
            "direction": "asc",
            "per_page": 100,
        }
        if since is not None:
            if since.tzinfo is None:
                raise ValueError("since must be timezone-aware")
            params["since"] = since.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

        while url:
            if params is None:
                response = await self._retry.request(self._client, "GET", url, "GitHub")
            else:
                response = await self._retry.request(self._client, "GET", url, "GitHub", params=params)
            payload = response.json()
            if not isinstance(payload, list):
                raise ConnectorError("GitHub returned an unexpected issues response")

            # The issues endpoint also includes pull requests. They have this key.
            issues = [
                item for item in payload
                if isinstance(item, dict) and "pull_request" not in item
            ]
            if issues:
                yield issues

            url = next_page_url(response, self.api_url, "GitHub")
            params = None  # The Link URL already carries the query for the next page.

    def map_record(self, raw: dict[str, Any]) -> CommonRecord:
        try:
            return CommonRecord(
                source=self.source,
                resource=self.resource,
                external_id=str(raw["id"]),
                title=raw["title"],
                body=raw.get("body"),
                state=raw["state"],
                url=raw["html_url"],
                created_at=raw["created_at"],
                updated_at=raw["updated_at"],
                closed_at=raw.get("closed_at"),
                raw_json=raw,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ConnectorError("GitHub returned an issue with invalid fields") from exc

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

