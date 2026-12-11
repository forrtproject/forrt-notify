from contextlib import contextmanager, nullcontext

import pytest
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


@pytest.fixture(autouse=True)
def _no_lease(monkeypatch):
    monkeypatch.setattr(
        "forrt_notify.cli._leased", lambda run_id, max_seconds: nullcontext((max_seconds, None))
    )


def test_unimplemented_stage_still_exits_2():
    result = CliRunner().invoke(app, ["run", "--stage", "extract"])
    assert result.exit_code == 2


def test_run_stage_enrich_is_dispatched(monkeypatch):
    calls = []
    monkeypatch.setattr("forrt_notify.cli._run_enrich_stage", lambda *a: calls.append(a))
    result = CliRunner().invoke(app, ["run", "--stage", "enrich", "--limit", "3"])
    assert result.exit_code == 0
    assert [c[:2] for c in calls] == [(3, None)]


def test_run_stage_check_is_dispatched(monkeypatch):
    calls = []
    monkeypatch.setattr("forrt_notify.cli._run_check_stage", lambda *a: calls.append(a))
    result = CliRunner().invoke(app, ["run", "--stage", "check", "--limit", "4"])
    assert result.exit_code == 0
    assert [c[:2] for c in calls] == [(4, None)]


def test_run_stage_gate_is_dispatched(monkeypatch):
    calls = []
    monkeypatch.setattr("forrt_notify.cli._run_gate_stage", lambda *a: calls.append(a))
    result = CliRunner().invoke(app, ["run", "--stage", "gate", "--limit", "4"])
    assert result.exit_code == 0
    assert [c[:2] for c in calls] == [(4, None)]


def test_run_stage_deliver_is_dispatched(monkeypatch):
    calls = []
    monkeypatch.setattr("forrt_notify.cli._run_deliver_stage", lambda *a: calls.append(a))
    result = CliRunner().invoke(app, ["run", "--stage", "deliver", "--limit", "4"])
    assert result.exit_code == 0
    assert [c[:2] for c in calls] == [(4, None)]


def test_run_stage_passes_one_run_id_to_lease_and_stage(monkeypatch):
    leased, calls = [], []

    @contextmanager
    def fake_leased(run_id, max_seconds):
        leased.append(run_id)
        yield max_seconds, None

    monkeypatch.setattr("forrt_notify.cli._leased", fake_leased)
    monkeypatch.setattr("forrt_notify.cli._run_gate_stage", lambda *a: calls.append(a))
    assert CliRunner().invoke(app, ["run", "--stage", "gate"]).exit_code == 0
    assert leased == [calls[0][2]]


def test_run_stage_hands_the_capped_budget_to_the_stage(monkeypatch):
    calls = []

    @contextmanager
    def fake_leased(run_id, max_seconds):
        yield 123.0, None

    monkeypatch.setattr("forrt_notify.cli._leased", fake_leased)
    monkeypatch.setattr("forrt_notify.cli._run_gate_stage", lambda *a: calls.append(a))
    assert (
        CliRunner().invoke(app, ["run", "--stage", "gate", "--max-seconds", "9999"]).exit_code == 0
    )
    assert calls[0][1] == 123.0


def test_unknown_source_for_ingest_exits_2_before_leasing(monkeypatch):
    def boom(*a):
        raise AssertionError("lease must not be taken")

    monkeypatch.setattr("forrt_notify.cli._leased", boom)
    result = CliRunner().invoke(app, ["run", "--stage", "ingest", "--source", "nope"])
    assert result.exit_code == 2


def test_root_app_hides_locals_in_pretty_exceptions():
    from forrt_notify.cli import app

    assert app.pretty_exceptions_show_locals is False
