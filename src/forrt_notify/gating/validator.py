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
    match_distance: float | None,
    same_work: bool | None,
    *,
    auto_pass_max: float,
    separate_notice: bool = False,
) -> GateDecision:
    if separate_notice:
        return GateDecision(_REJECT, "low", "separate_notice")
    if match_distance is not None and match_distance <= auto_pass_max:
        return GateDecision(_PASS, "high", "distance_auto_pass")
    if same_work:
        return GateDecision(_PASS, "high", "same_work")
    if match_distance is None:
        return GateDecision(_REJECT, "low", "distance_unavailable")
    return GateDecision(
        _REJECT, "low", "details_differ" if same_work is False else "distance_too_far"
    )
