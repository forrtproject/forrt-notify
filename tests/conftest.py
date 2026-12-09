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
