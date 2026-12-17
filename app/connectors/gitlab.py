from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx

from app.connectors.base import CommonRecord, ConnectorError
from app.connectors.pagination import next_page_url
from app.connectors.retry import RetryPolicy


class GitLabConnector:
    source = "gitlab"

    def __init__(
        self,
        project: str,
        token: str,
        base_url: str = "https://gitlab.com",
        client: httpx.AsyncClient | None = None,
        retry_policy: RetryPolicy | None = None,
    ) -> None:
        self.resource = project
        self.base_url = base_url.rstrip("/")
        self._project_path = quote(project, safe="")
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self.base_url,
            headers={"PRIVATE-TOKEN": token},
            timeout=30.0,
        )
        self._retry = retry_policy or RetryPolicy()

    @classmethod
    def from_env(cls, client: httpx.AsyncClient | None = None) -> "GitLabConnector":
        import os

        project = os.environ.get("GITLAB_PROJECT")
        token = os.environ.get("GITLAB_TOKEN")
        if not project or not token:
            raise ValueError("GITLAB_PROJECT and GITLAB_TOKEN must be set")
        return cls(
            project=project,
            token=token,
            base_url=os.environ.get("GITLAB_URL", "https://gitlab.com"),
            client=client,
        )

    async def check_connection(self) -> None:
        response = await self._retry.request(
            self._client, "GET", f"/api/v4/projects/{self._project_path}", "GitLab"
        )
        if response.is_error:
            raise ConnectorError(f"GitLab API request failed with HTTP {response.status_code}")

    async def fetch_pages(
        self, since: datetime | None
    ) -> AsyncIterator[list[dict[str, Any]]]:
        url = f"/api/v4/projects/{self._project_path}/issues"
        params: dict[str, str | int] | None = {
            "state": "all",
            "order_by": "updated_at",
            "sort": "asc",
            "per_page": 100,
        }
        if since is not None:
            if since.tzinfo is None:
                raise ValueError("since must be timezone-aware")
            params["updated_after"] = since.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

        while url:
            if params is None:
                response = await self._retry.request(self._client, "GET", url, "GitLab")
            else:
                response = await self._retry.request(
                    self._client, "GET", url, "GitLab", params=params
                )
            payload = response.json()
            if not isinstance(payload, list):
                raise ConnectorError("GitLab returned an unexpected issues response")
            issues = [item for item in payload if isinstance(item, dict)]
            if issues:
                yield issues
            url = next_page_url(response, f"{self.base_url}/api/v4", "GitLab")
            params = None

    def map_record(self, raw: dict[str, Any]) -> CommonRecord:
        try:
            return CommonRecord(
                source=self.source,
                resource=self.resource,
                external_id=str(raw["id"]),
                title=raw["title"],
                body=raw.get("description"),
                state=raw["state"],
                url=raw["web_url"],
                created_at=raw["created_at"],
                updated_at=raw["updated_at"],
                closed_at=raw.get("closed_at"),
                raw_json=raw,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ConnectorError("GitLab returned an issue with invalid fields") from exc

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
