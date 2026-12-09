"""Shared test setup.

Two kinds of tests live here:

* The original fast tests use in-memory SQLite and need nothing from this file.
* The Postgres integration tests (test_ledger.py, test_idempotency.py) run on a REAL PostgreSQL, because the
  guarantees we care about (row locks, partial unique indexes, CHECK constraints, enums, true concurrency)
  are Postgres behaviour that SQLite cannot show.

Where does that Postgres come from?  In order:
  1. PAYSPLIT_TEST_PG_URL, if you set it (must point at localhost, see the guard below);
  2. otherwise a throw-away cluster started from the PostgreSQL binaries on this machine (initdb + pg_ctl),
     in a temp directory, on a free port, destroyed at the end of the run.
If neither is possible the Postgres tests are SKIPPED (the suite still passes), never silently run elsewhere.
"""
import os

# Set before the app is imported: tests must never start the background scheduler against a real database.
os.environ.setdefault("SCHEDULER_ENABLED", "false")

import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

_PG_BIN_CANDIDATES = [Path(p) for p in ("/usr/lib/postgresql/16/bin", "/usr/lib/postgresql/15/bin", "/usr/lib/postgresql/14/bin")]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LocalPostgres:
    """A disposable PostgreSQL server in a temp dir. Trust auth on 127.0.0.1 only: it holds nothing but test data."""

    def __init__(self, bin_dir: Path):
        self.bin = bin_dir
        self.dir = Path(tempfile.mkdtemp(prefix="paysplit-pg-"))
        self.port = _free_port()
        self.url = f"postgresql+psycopg://paysplit@127.0.0.1:{self.port}/paysplit_test"

    def start(self) -> "LocalPostgres":
        data = self.dir / "data"
        run = lambda *args, **kw: subprocess.run([str(self.bin / args[0]), *args[1:]], check=True, capture_output=True, text=True, **kw)
        run("initdb", "-D", str(data), "-U", "paysplit", "-A", "trust", "--no-sync")
        run("pg_ctl", "-D", str(data), "-l", str(self.dir / "pg.log"), "-w", "-t", "60",
            "-o", f"-p {self.port} -c listen_addresses=127.0.0.1 -c fsync=off -c synchronous_commit=off -c full_page_writes=off "
                  f"-c unix_socket_directories={self.dir} -c max_connections=60", "start")
        run("createdb", "-h", "127.0.0.1", "-p", str(self.port), "-U", "paysplit", "paysplit_test")
        return self

    def stop(self) -> None:
        subprocess.run([str(self.bin / "pg_ctl"), "-D", str(self.dir / "data"), "-m", "immediate", "-w", "stop"], capture_output=True)
        shutil.rmtree(self.dir, ignore_errors=True)


def _assert_local(url: str) -> None:
    """Hard guard: these tests TRUNCATE every table. They may never run against Neon or any remote database."""
    host = make_url(url).host or ""
    if host not in ("127.0.0.1", "localhost", "::1", "") and not host.startswith("/"):
        raise RuntimeError(f"Refusing to run destructive Postgres tests against non-local host {host!r}")


@pytest.fixture(scope="session")
def pg_engine():
    from app.core.database import Base
    import app.models.audit_log, app.models.ledger, app.models.payment, app.models.reminder, app.models.rule, app.models.user  # noqa: F401

    cluster = None
    url = os.environ.get("PAYSPLIT_TEST_PG_URL")
    if url is None:
        bin_dir = next((b for b in _PG_BIN_CANDIDATES if (b / "postgres").exists()), None)
        if bin_dir is None:
            pytest.skip("No PostgreSQL available: set PAYSPLIT_TEST_PG_URL or install the postgresql server binaries")
        try:
            cluster = LocalPostgres(bin_dir).start()
        except (subprocess.CalledProcessError, OSError) as exc:  # e.g. running as root, or no permission
            pytest.skip(f"Could not start a local PostgreSQL ({type(exc).__name__}); set PAYSPLIT_TEST_PG_URL to use your own")
        url = cluster.url
    _assert_local(url)
    engine = create_engine(url, pool_size=10, max_overflow=20, pool_pre_ping=True)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()
    if cluster is not None:
        cluster.stop()


@pytest.fixture
def pg(pg_engine):
    """A sessionmaker on real Postgres with every table emptied first. Hands tests one clean database each."""
    from app.core.database import Base

    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with pg_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    return sessionmaker(bind=pg_engine, autoflush=False, autocommit=False)


@pytest.fixture
def pg_url_is_local(pg_engine):
    return make_url(str(pg_engine.url)).host
