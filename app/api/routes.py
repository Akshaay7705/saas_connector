from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.connectors.factory import configured_resource
from app.db.models import Record, SyncRun
from app.db.session import SessionLocal, engine
from app.schemas import RecordPage, StartSyncRequest, SyncRunResponse
from app.services.sync_engine import run_sync


router = APIRouter()


def get_session():
    with SessionLocal() as session:
        yield session


@router.post("/syncs", response_model=SyncRunResponse, status_code=status.HTTP_202_ACCEPTED)
def start_sync(
    request: StartSyncRequest,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
) -> SyncRun:
    try:
        resource = configured_resource(request.source)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    now = datetime.now(timezone.utc)
    run = SyncRun(
        id=str(uuid4()), source=request.source, resource=resource, status="running",
        records_fetched=0, records_written=0, started_at=now,
    )
    session.add(run)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail="A sync is already running for this source") from exc
    background_tasks.add_task(run_sync, run.id, run.source, run.resource)
    return run


@router.get("/syncs/{run_id}", response_model=SyncRunResponse)
def get_sync(run_id: str, session: Session = Depends(get_session)) -> SyncRun:
    run = session.get(SyncRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Sync run not found")
    return run


@router.get("/records", response_model=RecordPage)
def list_records(
    source: str | None = Query(default=None, pattern="^(github|gitlab)$"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> RecordPage:
    query = select(Record)
    count_query = select(func.count()).select_from(Record)
    if source:
        query = query.where(Record.source == source)
        count_query = count_query.where(Record.source == source)
    items = session.scalars(
        query.order_by(Record.updated_at.desc(), Record.id.desc()).limit(limit).offset(offset)
    ).all()
    total = session.scalar(count_query) or 0
    return RecordPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/health")
def health() -> dict[str, str]:
    try:
        with SessionLocal() as session:
            session.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc
    return {"status": "ok"}


def recover_interrupted_runs() -> None:
    with SessionLocal.begin() as session:
        session.query(SyncRun).filter(SyncRun.status == "running").update(
            {
                SyncRun.status: "failed",
                SyncRun.error: "Process restarted while sync was running",
                SyncRun.finished_at: datetime.now(timezone.utc),
            },
            synchronize_session=False,
        )
