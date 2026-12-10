from dataclasses import dataclass

from forrt_notify.pipeline.run_all import STAGES, run_all


@dataclass
class Result:
    errors: int = 0
    done: int = 1


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def runners(calls, clock=None, *, advance=0.0, results=None, raises=None):
    results = results or {}
    raises = raises or {}

    def make(name):
        def run(limit, remaining):
            calls.append((name, limit, remaining))
            if clock:
                clock.now += advance
            if name in raises:
                raise raises[name]
            return results.get(name, Result())

        return run

    return {name: make(name) for name in STAGES}


def test_runs_in_order():
    calls = []
    result = run_all(runners(calls), limit=7, max_seconds=None, run_id="r1")
    assert [c[0] for c in calls] == list(STAGES)
    assert all(c[1:] == (7, None) for c in calls)
    assert list(result.stages) == list(STAGES)
    assert result.stages["ingest"] == {"errors": 0, "done": 1}
    assert result.run_id == "r1"
    assert result.errors == 0


def test_budget_skips_remaining():
    calls, clock = [], FakeClock()
    result = run_all(
        runners(calls, clock, advance=6.0), limit=1, max_seconds=10.0, run_id="r", clock=clock
    )
    assert [c[0] for c in calls] == ["ingest", "parse"]
    assert calls[1][2] == 4.0
    assert result.stages["enrich"] == {"skipped": "budget"}
    assert result.stages["deliver"] == {"skipped": "budget"}
    assert result.errors == 0


def test_failed_stage_does_not_stop_later():
    calls = []
    result = run_all(
        runners(calls, raises={"parse": RuntimeError("boom")}),
        limit=1,
        max_seconds=None,
        run_id="r",
    )
    assert [c[0] for c in calls] == list(STAGES)
    assert result.stages["parse"] == {"failed": "RuntimeError"}
    assert result.errors == 1


def test_errors_summed():
    calls = []
    result = run_all(
        runners(calls, results={"check": Result(errors=2), "gate": Result(errors=3)}),
        limit=1,
        max_seconds=None,
        run_id="r",
    )
    assert result.errors == 5


def test_before_stage_called_for_each_run_stage():
    calls, ticks = [], []
    run_all(
        runners(calls), limit=1, max_seconds=None, run_id="r", before_stage=lambda: ticks.append(1)
    )
    assert len(ticks) == len(STAGES)
