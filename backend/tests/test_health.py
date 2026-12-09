from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.deps import get_db
from app.main import app

client = TestClient(app)


def test_health_check_returns_ok_after_database_query() -> None:
    class StubSession:
        statement = None

        def execute(self, query):
            self.statement = query

    db = StubSession()
    app.dependency_overrides[get_db] = lambda: db
    try:
        response = client.get("/api/v1/health")
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert str(db.statement) == str(text("SELECT 1"))


def test_health_check_returns_service_unavailable_when_database_fails() -> None:
    class FailedSession:
        def execute(self, query):
            raise SQLAlchemyError("database unavailable")

    app.dependency_overrides[get_db] = lambda: FailedSession()
    try:
        response = client.get("/api/v1/health")
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 503
    assert response.json() == {"detail": "Database is unavailable"}


def test_frontend_origin_is_allowed_by_cors() -> None:
    response = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
