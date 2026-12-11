from typer.testing import CliRunner

from forrt_notify.cli import app


def test_cli_help_lists_app_name():
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "forrt-notify" in result.output.lower() or "usage" in result.output.lower()


def test_version_option():
    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert "0.1.0" in result.output


def test_unimplemented_stage_still_exits_2():
    result = CliRunner().invoke(app, ["run", "--stage", "extract"])
    assert result.exit_code == 2


def test_run_stage_enrich_is_dispatched(monkeypatch):
    calls = []
    monkeypatch.setattr("forrt_notify.cli._run_enrich_stage", lambda *a: calls.append(a))
    result = CliRunner().invoke(app, ["run", "--stage", "enrich", "--limit", "3"])
    assert result.exit_code == 0
    assert calls == [(3, None)]


def test_run_stage_check_is_dispatched(monkeypatch):
    calls = []
    monkeypatch.setattr("forrt_notify.cli._run_check_stage", lambda *a: calls.append(a))
    result = CliRunner().invoke(app, ["run", "--stage", "check", "--limit", "4"])
    assert result.exit_code == 0
    assert calls == [(4, None)]


def test_run_stage_gate_is_dispatched(monkeypatch):
    calls = []
    monkeypatch.setattr("forrt_notify.cli._run_gate_stage", lambda *a: calls.append(a))
    result = CliRunner().invoke(app, ["run", "--stage", "gate", "--limit", "4"])
    assert result.exit_code == 0
    assert calls == [(4, None)]


def test_run_stage_deliver_is_dispatched(monkeypatch):
    calls = []
    monkeypatch.setattr("forrt_notify.cli._run_deliver_stage", lambda *a: calls.append(a))
    result = CliRunner().invoke(app, ["run", "--stage", "deliver", "--limit", "4"])
    assert result.exit_code == 0
    assert calls == [(4, None)]
