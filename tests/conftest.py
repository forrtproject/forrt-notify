import socket

import pytest
import structlog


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
def _no_repo_dotenv(tmp_path, monkeypatch):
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
