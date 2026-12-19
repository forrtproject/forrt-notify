import pytest

from forrt_notify.gating import GateDecision, GateStatus, gate

T = {"auto_pass_max": 0.32}


@pytest.mark.parametrize(
    ("distance", "same_work", "status", "confidence", "reason"),
    [
        (0.0, None, "auto_pass", "high", "distance_auto_pass"),
        (0.32, False, "auto_pass", "high", "distance_auto_pass"),
        (0.9, True, "auto_pass", "high", "same_work"),
        (0.3200001, None, "rejected", "low", "distance_too_far"),
        (0.3200001, False, "rejected", "low", "details_differ"),
        (None, None, "rejected", "low", "distance_unavailable"),
    ],
)
def test_gate_sends_matches_and_drops_the_rest(distance, same_work, status, confidence, reason):
    d = gate(distance, same_work, **T)
    assert (d.status, d.confidence, d.reason) == (status, confidence, reason)


def test_decision_is_frozen_and_status_is_enum():
    d = gate(0.1, None, **T)
    assert isinstance(d, GateDecision)
    assert d.status is GateStatus.AUTO_PASS
    with pytest.raises(AttributeError):
        d.reason = "x"  # type: ignore[misc]


def test_separate_notice_is_rejected_however_close():
    assert gate(0.0, True, separate_notice=True, **T).reason == "separate_notice"
