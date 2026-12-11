from contextlib import nullcontext

import pytest
import typer
from typer.testing import CliRunner

from forrt_notify.cli import app

BUDGET = 1000.0


@pytest.fixture(autouse=True)
def _no_lease(monkeypatch):
    monkeypatch.setattr(
        "forrt_notify.cli._leased", lambda run_id, max_seconds: nullcontext((BUDGET, lambda: None))
    )


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--stage", "gate", "--paper", "osf:1"],
        ["--stage", "deliver"],
        ["--stage", "nope"],
    ],
)
def test_retry_argument_validation_exits_2(args):
    result = CliRunner().invoke(app, ["retry", *args])
    assert result.exit_code == 2


def test_retry_unknown_paper_exits_2(monkeypatch):
    def unknown(session_factory, papers, stage):
        raise typer.Exit(2)

    monkeypatch.setattr("forrt_notify.cli._plan_retry", unknown)
    monkeypatch.setattr("forrt_notify.cli._session_factory", lambda settings: None)
    assert CliRunner().invoke(app, ["retry", "--paper", "nope"]).exit_code == 2


def _stub_stages(monkeypatch, events, plan):
    monkeypatch.setattr("forrt_notify.cli._session_factory", lambda settings: None)
    monkeypatch.setattr("forrt_notify.cli._plan_retry", lambda sf, papers, stage: plan)
    monkeypatch.setattr(
        "forrt_notify.cli._requeue_ids", lambda sf, ids: events.append(("requeue", ids))
    )
    for name in ("parse", "enrich", "check", "gate"):
        monkeypatch.setattr(
            f"forrt_notify.cli._run_{name}_stage",
            lambda *a, name=name: events.append((name, a[-1], a[1])),
        )


def test_retry_runs_each_stage_in_order_with_only_its_documents(monkeypatch):
    events = []
    _stub_stages(monkeypatch, events, {"gate": [3], "enrich": [1, 2]})
    result = CliRunner().invoke(app, ["retry", "--paper", "a", "--paper", "b", "--paper", "c"])
    assert result.exit_code == 0
    assert [e[:2] for e in events if e[0] != "requeue"] == [("enrich", [1, 2]), ("gate", [3])]


def test_retry_requeues_each_stage_just_before_it_runs(monkeypatch):
    events = []
    _stub_stages(monkeypatch, events, {"parse": [1], "enrich": [2]})
    CliRunner().invoke(app, ["retry", "--stage", "parse"])
    assert [e[:2] for e in events] == [
        ("requeue", [1]),
        ("parse", [1]),
        ("requeue", [2]),
        ("enrich", [2]),
    ]


def test_retry_renews_the_lease_and_passes_the_remaining_budget(monkeypatch):
    events = []
    _stub_stages(monkeypatch, events, {"parse": [1], "gate": [2]})
    renewals = []
    monkeypatch.setattr(
        "forrt_notify.cli._leased",
        lambda run_id, max_seconds: nullcontext((BUDGET, lambda: renewals.append(1))),
    )
    CliRunner().invoke(app, ["retry", "--stage", "parse"])
    assert len(renewals) == 2
    budgets = [e[2] for e in events if e[0] != "requeue"]
    assert all(0 < b <= BUDGET for b in budgets)


def test_retry_exit_code_reflects_a_failing_stage(monkeypatch):
    monkeypatch.setattr("forrt_notify.cli._session_factory", lambda settings: None)
    monkeypatch.setattr("forrt_notify.cli._plan_retry", lambda sf, p, s: {"gate": [1]})
    monkeypatch.setattr("forrt_notify.cli._requeue_ids", lambda sf, ids: None)

    def failing(*a):
        raise typer.Exit(1)

    monkeypatch.setattr("forrt_notify.cli._run_gate_stage", failing)
    assert CliRunner().invoke(app, ["retry", "--stage", "gate"]).exit_code == 1
