from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from forrt_notify.gating.validator import GateStatus
from forrt_notify.models.db import Document, FindingRow, Reference

_PASSED = {GateStatus.AUTO_PASS, GateStatus.APPROVED}


@dataclass(frozen=True)
class GatedFinding:
    finding_id: int
    gate_status: GateStatus
    gated_at: datetime | None
    expires_at: datetime | None


@dataclass(frozen=True)
class SendDecision:
    ready: bool
    finding_ids: tuple[int, ...]
    hold_until: datetime | None
    reason: str


def send_decision(
    findings: Sequence[GatedFinding], *, now: datetime, mixed_hold: timedelta
) -> SendDecision:
    passed = sorted(f.finding_id for f in findings if f.gate_status in _PASSED)
    pending = [
        f
        for f in findings
        if f.gate_status is GateStatus.PENDING_REVIEW
        and (f.expires_at is None or f.expires_at > now)
    ]
    if not passed:
        reason = "awaiting_review" if pending else "nothing_passed"
        return SendDecision(False, (), None, reason)
    if not pending:
        return SendDecision(True, tuple(passed), None, "all_passed")

    starts = [
        f.gated_at
        for f in findings
        if f.gated_at is not None and (f.gate_status in _PASSED or f in pending)
    ]
    hold_until = min(starts) + mixed_hold if starts else now
    if now < hold_until:
        return SendDecision(False, (), hold_until, "mixed_hold")
    return SendDecision(True, tuple(passed), None, "mixed_hold_elapsed")


def find_ready(
    session: Session, *, now: datetime, mixed_hold: timedelta, limit: int
) -> list[tuple[int, SendDecision]]:
    if limit <= 0:
        return []
    owner = func.coalesce(FindingRow.document_id, Reference.document_id)
    passed = [s.value for s in _PASSED]
    candidates = (
        select(owner)
        .select_from(FindingRow)
        .outerjoin(Reference, FindingRow.reference_id == Reference.id)
        .where(FindingRow.gate_status.in_(passed))
    )
    rows = session.execute(
        select(owner.label("doc_id"), FindingRow)
        .select_from(FindingRow)
        .outerjoin(Reference, FindingRow.reference_id == Reference.id)
        .join(Document, Document.id == owner)
        .where(Document.status == "gated", Document.id.in_(candidates))
        .order_by(owner, FindingRow.id)
    ).all()
    by_doc: dict[int, list[GatedFinding]] = {}
    for doc_id, r in rows:
        by_doc.setdefault(doc_id, []).append(
            GatedFinding(r.id, GateStatus(r.gate_status), r.gated_at, r.expires_at)
        )
    ready: list[tuple[int, SendDecision]] = []
    for doc_id, findings in by_doc.items():
        decision = send_decision(findings, now=now, mixed_hold=mixed_hold)
        if decision.ready:
            ready.append((doc_id, decision))
            if len(ready) >= limit:
                break
    return ready
