import pytest
import structlog


@pytest.fixture(autouse=True)
def _reset_structlog():
    yield
    structlog.reset_defaults()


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
