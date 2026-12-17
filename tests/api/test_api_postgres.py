from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.db.models import SyncRun
from app.main import app


def test_api_start_rejects_duplicate_run_and_recovers_stale_run(
    postgres_db, monkeypatch
) -> None:
    import app.api.routes as routes

    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/widget")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")

    with postgres_db.begin() as session:
        session.add(
            SyncRun(
                id="stale-run",
                source="gitlab",
                resource="group/project",
                status="running",
                records_fetched=0,
                records_written=0,
                started_at=datetime.now(timezone.utc),
            )
        )

    async def no_op_sync(run_id: str, source: str, resource: str) -> None:
        return None

    monkeypatch.setattr(routes, "run_sync", no_op_sync)
    with TestClient(app) as client:
        health = client.get("/health")
        started = client.post("/syncs", json={"source": "github"})
        duplicate = client.post("/syncs", json={"source": "github"})
        run = client.get(f"/syncs/{started.json()['id']}")
        records = client.get("/records?source=github")
        stale = client.get("/syncs/stale-run")

    assert health.status_code == 200
    assert started.status_code == 202
    assert started.json()["resource"] == "acme/widget"
    assert duplicate.status_code == 409
    assert run.json()["status"] == "running"
    assert records.json()["total"] == 0
    assert stale.json()["status"] == "failed"
    assert stale.json()["finished_at"] is not None
