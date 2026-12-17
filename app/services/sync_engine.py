from datetime import datetime, timedelta, timezone

from sqlalchemy.dialects.postgresql import insert
from app.connectors.base import ConnectorError
from app.connectors.factory import create_connector
from app.db.models import Record, SyncCursor, SyncRun
from app.db.session import SessionLocal
from app.settings import settings


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def run_sync(run_id: str, source: str, resource: str) -> None:
    """Fetch pages, commit each page, then advance the cursor only on success."""
    connector = None
    watermark = _utcnow()
    try:
        connector = create_connector(source)
        with SessionLocal() as session:
            run = session.get(SyncRun, run_id)
            if run is None:
                return
            cursor = session.get(SyncCursor, (source, resource))
            since = cursor.updated_through - timedelta(seconds=settings.cursor_overlap_seconds) if cursor else None

        await connector.check_connection()
        async for raw_page in connector.fetch_pages(since):
            common_records = [connector.map_record(raw) for raw in raw_page]
            with SessionLocal.begin() as session:
                for record in common_records:
                    values = record.model_dump(exclude={"raw_json"})
                    values["raw_json"] = record.raw_json
                    values["synced_at"] = _utcnow()
                    statement = insert(Record).values(**values)
                    statement = statement.on_conflict_do_update(
                        constraint="uq_records_identity",
                        set_={
                            "title": statement.excluded.title,
                            "body": statement.excluded.body,
                            "state": statement.excluded.state,
                            "url": statement.excluded.url,
                            "created_at": statement.excluded.created_at,
                            "updated_at": statement.excluded.updated_at,
                            "closed_at": statement.excluded.closed_at,
                            "raw_json": statement.excluded.raw_json,
                            "synced_at": statement.excluded.synced_at,
                        },
                    )
                    session.execute(statement)
                run = session.get(SyncRun, run_id)
                run.records_fetched += len(raw_page)
                run.records_written += len(common_records)
        with SessionLocal.begin() as session:
            cursor_insert = insert(SyncCursor).values(
                source=source, resource=resource, updated_through=watermark, updated_at=_utcnow()
            )
            session.execute(
                cursor_insert.on_conflict_do_update(
                    index_elements=[SyncCursor.source, SyncCursor.resource],
                    set_={"updated_through": watermark, "updated_at": _utcnow()},
                )
            )
            run = session.get(SyncRun, run_id)
            run.status = "succeeded"
            run.finished_at = _utcnow()
            run.error = None
    except Exception as exc:
        # Connector errors are deliberately credential-free. Unexpected errors
        # get a generic message so exception details cannot leak request headers.
        error = str(exc) if isinstance(exc, (ConnectorError, ValueError)) else "Sync failed due to an internal error"
        with SessionLocal.begin() as session:
            run = session.get(SyncRun, run_id)
            if run is not None:
                run.status = "failed"
                run.error = error[:1000]
                run.finished_at = _utcnow()
    finally:
        if connector is not None:
            await connector.aclose()
