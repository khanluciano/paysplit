from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.core.database import Base
from app.core.rate_limit import limiter
from app.main import app
from app.models.waitlist import WaitlistEntry


@pytest.fixture
def env(monkeypatch):
    import app.api.v1.public as public_module

    monkeypatch.setattr(public_module, "get_settings", lambda: SimpleNamespace(app_store_url="", google_play_url="https://play.example/paysplit"))
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    limiter.reset()
    with TestClient(app) as client:
        yield client, Session
    app.dependency_overrides.pop(get_db, None)
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_landing_content_needs_no_auth_and_reports_store_availability(env):
    client, _ = env
    body = client.get("/api/v1/public/landing").json()
    assert "salary" in body["headline"].lower()
    assert len(body["features"]) >= 3
    assert body["appStore"] == {"url": None, "available": False}
    assert body["googlePlay"] == {"url": "https://play.example/paysplit", "available": True}


def test_waitlist_is_idempotent_and_normalizes_email(env):
    client, Session = env
    first = client.post("/api/v1/public/waitlist", json={"email": "  Ada@Example.COM ", "platform": "ios"})
    again = client.post("/api/v1/public/waitlist", json={"email": "ada@example.com", "platform": "ios"})
    other = client.post("/api/v1/public/waitlist", json={"email": "ada@example.com", "platform": "android"})
    assert first.status_code == again.status_code == other.status_code == 200
    assert first.json() == again.json()  # no signal about whether the email was already listed
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(WaitlistEntry)) == 2
        assert db.scalar(select(WaitlistEntry.email).limit(1)) == "ada@example.com"


def test_waitlist_rejects_bad_input(env):
    client, _ = env
    assert client.post("/api/v1/public/waitlist", json={"email": "not-an-email"}).status_code == 422
    assert client.post("/api/v1/public/waitlist", json={"email": "a@example.com", "platform": "symbian"}).status_code == 422


def test_waitlist_is_rate_limited(env):
    client, _ = env
    codes = [client.post("/api/v1/public/waitlist", json={"email": f"u{i}@example.com"}).status_code for i in range(7)]
    assert codes[:5] == [200] * 5 and 429 in codes[5:]
