from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict


class CommonRecord(BaseModel):
    """Provider-independent fields stored for every synced issue."""

    model_config = ConfigDict(frozen=True)

    source: str
    resource: str
    external_id: str
    title: str
    body: str | None
    state: str
    url: str
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None
    raw_json: dict[str, Any]


class Connector(Protocol):
    """The interface the generic sync engine will use for every provider."""

    source: str
    resource: str

    async def check_connection(self) -> None: ...

    def fetch_pages(
        self, since: datetime | None
    ) -> AsyncIterator[list[dict[str, Any]]]: ...

    def map_record(self, raw: dict[str, Any]) -> CommonRecord: ...

    async def aclose(self) -> None: ...


class ConnectorError(Exception):
    """Safe-to-display connector failure; it never includes credentials."""
