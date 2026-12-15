from sqlalchemy import func, select
from sqlalchemy.orm import Session

from forrt_notify.gating.validator import GateStatus
from forrt_notify.models.db import Document, FindingRow, Reference


def find_ready(session: Session, *, limit: int) -> list[tuple[int, tuple[int, ...]]]:
    """Gated documents with the ids of their passed findings."""
    if limit <= 0:
        return []
    owner = func.coalesce(FindingRow.document_id, Reference.document_id)
    rows = session.execute(
        select(owner, FindingRow.id)
        .select_from(FindingRow)
        .outerjoin(Reference, FindingRow.reference_id == Reference.id)
        .join(Document, Document.id == owner)
        .where(Document.status == "gated", FindingRow.gate_status == GateStatus.AUTO_PASS.value)
        .order_by(owner, FindingRow.id)
    ).all()
    by_doc: dict[int, list[int]] = {}
    for doc_id, finding_id in rows:
        by_doc.setdefault(doc_id, []).append(finding_id)
    return [(doc_id, tuple(ids)) for doc_id, ids in list(by_doc.items())[:limit]]
