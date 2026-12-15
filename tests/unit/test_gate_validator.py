import pytest

from forrt_notify.gating import GateDecision, GateStatus, gate

T = {"auto_pass_max": 0.22}


@pytest.mark.parametrize(
    ("source", "distance", "status", "confidence", "reason"),
    [
        ("raw", None, "auto_pass", "high", "doi_in_citation"),
        ("raw", 0.9, "auto_pass", "high", "doi_in_citation"),
        ("grobid", 0.0, "auto_pass", "high", "distance_auto_pass"),
        ("crossref", 0.22, "auto_pass", "high", "distance_auto_pass"),
        ("openalex", 0.2200001, "rejected", "low", "distance_too_far"),
        ("grobid", None, "rejected", "low", "distance_unavailable"),
        (None, 0.1, "auto_pass", "high", "distance_auto_pass"),
    ],
)
def test_gate_sends_close_matches_and_drops_the_rest(source, distance, status, confidence, reason):
    d = gate(source, distance, **T)
    assert (d.status, d.confidence, d.reason) == (status, confidence, reason)


def test_decision_is_frozen_and_status_is_enum():
    d = gate("raw", None, **T)
    assert isinstance(d, GateDecision)
    assert d.status is GateStatus.AUTO_PASS
    with pytest.raises(AttributeError):
        d.reason = "x"  # type: ignore[misc]
