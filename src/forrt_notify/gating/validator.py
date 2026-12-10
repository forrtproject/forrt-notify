from dataclasses import dataclass
from enum import StrEnum


class GateStatus(StrEnum):
    UNGATED = "ungated"
    AUTO_PASS = "auto_pass"
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


@dataclass(frozen=True)
class GateDecision:
    status: GateStatus
    confidence: str
    reason: str


_AUTO_PASS = GateStatus.AUTO_PASS
_PENDING = GateStatus.PENDING_REVIEW


def gate(
    doi_source: str | None,
    match_distance: float | None,
    *,
    auto_pass_max: float,
    review_max: float,
) -> GateDecision:
    if doi_source == "raw":
        return GateDecision(_AUTO_PASS, "high", "doi_in_citation")
    if match_distance is None:
        return GateDecision(_PENDING, "borderline", "distance_unavailable")
    if match_distance <= auto_pass_max:
        return GateDecision(_AUTO_PASS, "high", "distance_auto_pass")
    if match_distance <= review_max:
        return GateDecision(_PENDING, "borderline", "distance_borderline")
    return GateDecision(GateStatus.REJECTED, "low", "distance_too_far")
