from dataclasses import dataclass
from enum import StrEnum


class GateStatus(StrEnum):
    UNGATED = "ungated"
    AUTO_PASS = "auto_pass"
    REJECTED = "rejected"


@dataclass(frozen=True)
class GateDecision:
    status: GateStatus
    confidence: str
    reason: str


_PASS = GateStatus.AUTO_PASS
_REJECT = GateStatus.REJECTED


def gate(
    doi_source: str | None, match_distance: float | None, *, auto_pass_max: float
) -> GateDecision:
    if doi_source == "raw":
        return GateDecision(_PASS, "high", "doi_in_citation")
    if match_distance is None:
        return GateDecision(_REJECT, "low", "distance_unavailable")
    if match_distance <= auto_pass_max:
        return GateDecision(_PASS, "high", "distance_auto_pass")
    return GateDecision(_REJECT, "low", "distance_too_far")
