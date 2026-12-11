import builtins
import sys

import pytest
from typer.testing import CliRunner

from forrt_notify import dashboard as dashboard_pkg
from forrt_notify.cli import app


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "notify.db"
    path.touch()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")
    return path


@pytest.fixture
def served(monkeypatch):
    calls = []
    monkeypatch.setattr("uvicorn.run", lambda web, **kw: calls.append(kw))
    return calls


def test_dashboard_defaults_to_localhost(db_path, served):
    result = CliRunner().invoke(app, ["dashboard"])
    assert result.exit_code == 0
    assert served == [{"host": "127.0.0.1", "port": 8765, "log_level": "warning"}]
    assert "Warning" not in result.output


def test_dashboard_warns_on_public_host(db_path, served):
    result = CliRunner().invoke(app, ["dashboard", "--host", "0.0.0.0"])
    assert result.exit_code == 0
    assert (
        "Warning: the dashboard has no authentication; binding to 0.0.0.0 "
        "exposes it to your network." in result.output
    )
    assert served[0]["host"] == "0.0.0.0"


def test_dashboard_missing_db_exits_1_and_creates_nothing(tmp_path, monkeypatch, served):
    missing = tmp_path / "missing.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{missing}")
    result = CliRunner().invoke(app, ["dashboard"])
    assert result.exit_code == 1
    assert "Database not found" in result.output
    assert not missing.exists()
    assert served == []


def test_dashboard_without_extra_explains_install(db_path, monkeypatch):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "forrt_notify.dashboard.api":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    result = CliRunner().invoke(app, ["dashboard"])
    assert result.exit_code == 1
    assert "uv sync --extra dashboard" in result.output


def test_dashboard_reports_unbuilt_frontend(db_path, served, tmp_path, monkeypatch):
    empty = tmp_path / "static"
    empty.mkdir()
    monkeypatch.setattr(dashboard_pkg, "STATIC_DIR", empty)
    result = CliRunner().invoke(app, ["dashboard"])
    assert result.exit_code == 0
    assert "Frontend not built" in result.output
    assert len(served) == 1


def test_dashboard_invalid_url_prints_one_line(monkeypatch, served):
    monkeypatch.setenv("DATABASE_URL", "not-a-url-secret")
    result = CliRunner().invoke(app, ["dashboard"])
    assert result.exit_code == 1
    assert "Invalid DATABASE_URL" in result.output
    assert "secret" not in result.output
    assert served == []


def test_dashboard_restricts_hosts_when_local(db_path, monkeypatch):
    seen = {}

    def fake_create_app(engine, **kw):
        seen.update(kw)
        return object()

    monkeypatch.setattr("forrt_notify.dashboard.api.create_app", fake_create_app)
    monkeypatch.setattr("uvicorn.run", lambda web, **kw: None)
    CliRunner().invoke(app, ["dashboard"])
    assert "localhost" in seen["allowed_hosts"]
    CliRunner().invoke(app, ["dashboard", "--host", "0.0.0.0"])
    assert seen["allowed_hosts"] is None


def test_dashboard_brackets_ipv6_in_url(db_path, served):
    result = CliRunner().invoke(app, ["dashboard", "--host", "::1"])
    assert "http://[::1]:8765" in result.output


def _captured_app_kwargs(monkeypatch):
    seen = {}

    def fake_create_app(engine, **kw):
        seen.update(kw)
        return object()

    monkeypatch.setattr("forrt_notify.dashboard.api.create_app", fake_create_app)
    monkeypatch.setattr("uvicorn.run", lambda web, **kw: None)
    return seen


def test_dashboard_enables_actions_on_local_host(db_path, monkeypatch):
    seen = _captured_app_kwargs(monkeypatch)
    CliRunner().invoke(app, ["dashboard"])
    assert seen["write_engine"] is not None
    assert callable(seen["launcher"])


def test_dashboard_read_only_flag_disables_actions(db_path, monkeypatch):
    seen = _captured_app_kwargs(monkeypatch)
    CliRunner().invoke(app, ["dashboard", "--read-only"])
    assert seen["write_engine"] is None
    assert seen["launcher"] is None


def test_dashboard_public_host_disables_actions(db_path, monkeypatch):
    seen = _captured_app_kwargs(monkeypatch)
    CliRunner().invoke(app, ["dashboard", "--host", "0.0.0.0"])
    assert seen["write_engine"] is None
    assert seen["launcher"] is None


def test_launcher_runs_the_cli_detached_and_logs_to_a_file(monkeypatch, tmp_path):
    import subprocess

    from forrt_notify.cli import _launch_cli

    popen = []
    handle = object()

    def fake_popen(args, **kw):
        popen.append((args, kw))
        return handle

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))
    assert _launch_cli(["retry", "--stage", "gate"]) is handle
    [(args, kw)] = popen
    assert args == [sys.executable, "-m", "forrt_notify", "retry", "--stage", "gate"]
    assert kw["start_new_session"] is True
    assert kw["stdin"] == subprocess.DEVNULL
    assert kw["stdout"] is kw["stderr"]
    assert kw["stdout"].name == str(tmp_path / "forrt-notify-retry.log")
    assert kw["stdout"].mode == "ab"
