from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class StartSyncRequest(BaseModel):
    source: Literal["github", "gitlab"]


class SyncRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    source: str
    resource: str
    status: str
    records_fetched: int
    records_written: int
    error: str | None
    started_at: datetime
    finished_at: datetime | None


class RecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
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
    raw_json: dict
    synced_at: datetime


class RecordPage(BaseModel):
    items: list[RecordResponse]
    total: int
    limit: int
    offset: int
