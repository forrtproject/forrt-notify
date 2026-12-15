import os
import socket
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
import sqlalchemy as sa
import structlog
from sqlalchemy.engine import make_url

from forrt_notify.models.db import Base, make_engine, make_session_factory

REPO_ROOT = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture(autouse=True)
def _reset_structlog():
    yield
    structlog.reset_defaults()


_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "testserver"}


@pytest.fixture(autouse=True)
def _no_live_network(monkeypatch):
    real_connect = socket.socket.connect

    # respx and TestClient never open sockets, so any outside connection is a test leak.
    def guarded(sock, address):
        host = address[0] if isinstance(address, tuple) else None
        if host is not None and host not in _LOCAL_HOSTS:
            raise RuntimeError(f"live network blocked in tests: {host}")
        return real_connect(sock, address)

    real_getaddrinfo = socket.getaddrinfo

    def guarded_lookup(host, *args, **kwargs):
        if host not in _LOCAL_HOSTS and host is not None:
            raise RuntimeError(f"live network blocked in tests: {host}")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_lookup)


@pytest.fixture(autouse=True)
def _no_outside_settings(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / "no.env"))
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def reports(monkeypatch):
    from forrt_notify.pipeline.activity import ActivityReporter

    calls: list[tuple[str, dict]] = []

    class Spy(ActivityReporter):
        def report(self, step, **kw):
            calls.append((step, kw))
            super().report(step, **kw)

    for module in (
        "forrt_notify.sources.ingest",
        "forrt_notify.pipeline.parse",
        "forrt_notify.pipeline.enrich",
        "forrt_notify.pipeline.check",
        "forrt_notify.pipeline.gate",
        "forrt_notify.pipeline.deliver",
    ):
        monkeypatch.setattr(f"{module}.ActivityReporter", Spy)
    return calls


def pytest_sessionstart(session):
    if TEST_DATABASE_URL and "test" not in (make_url(TEST_DATABASE_URL).database or ""):
        pytest.exit(
            "TEST_DATABASE_URL must point at a database whose name contains 'test'", returncode=2
        )


def pytest_collection_modifyitems(config, items):
    skip_sqlite = pytest.mark.skip(reason="SQLite-specific")
    skip_postgres = pytest.mark.skip(reason="needs TEST_DATABASE_URL")
    for item in items:
        if TEST_DATABASE_URL and "sqlite_only" in item.keywords:
            item.add_marker(skip_sqlite)
        if not TEST_DATABASE_URL and "postgres_only" in item.keywords:
            item.add_marker(skip_postgres)


@pytest.fixture
def database_url(tmp_path) -> Iterator[str]:
    if not TEST_DATABASE_URL:
        yield f"sqlite:///{tmp_path / 'test.db'}"
        return
    schema = f"t_{uuid.uuid4().hex[:12]}"
    admin = sa.create_engine(TEST_DATABASE_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f"CREATE SCHEMA {schema}"))
    url = make_url(TEST_DATABASE_URL).update_query_dict(
        {"options": f"-csearch_path={schema}", "application_name": schema}
    )
    try:
        yield url.render_as_string(hide_password=False)
    finally:
        with admin.connect() as conn:
            conn.execute(
                sa.text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE pid <> pg_backend_pid() AND datname = current_database() "
                    "AND application_name = :app"
                ),
                {"app": schema},
            )
            conn.execute(sa.text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        admin.dispose()


@pytest.fixture
def engine(database_url):
    eng = make_engine(database_url)
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session_factory(engine):
    return make_session_factory(engine)


@pytest.fixture
def migrated_url(database_url, monkeypatch):
    from alembic.config import Config

    from alembic import command

    monkeypatch.setenv("DATABASE_URL", database_url)
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    command.upgrade(cfg, "head")
    return database_url
