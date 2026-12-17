import os

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import Base


@pytest.fixture
def postgres_db(monkeypatch):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run the real PostgreSQL integration tests")
    test_engine = create_engine(url, pool_pre_ping=True)
    Base.metadata.drop_all(test_engine)
    Base.metadata.create_all(test_engine)
    test_sessions = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)

    import app.services.sync_engine as sync_engine
    import app.api.routes as routes

    monkeypatch.setattr(sync_engine, "SessionLocal", test_sessions)
    monkeypatch.setattr(routes, "SessionLocal", test_sessions)
    yield test_sessions
    Base.metadata.drop_all(test_engine)
    test_engine.dispose()
