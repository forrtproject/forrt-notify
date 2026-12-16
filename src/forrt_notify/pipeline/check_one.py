import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from forrt_notify.checks.base import CheckModule
from forrt_notify.config import GatingSettings
from forrt_notify.doi import normalize_doi
from forrt_notify.gating import GateDecision
from forrt_notify.gating.citation_check import gate_reference
from forrt_notify.models.schemas import ExtractedReference, Finding, SourceDocument, WorkType
from forrt_notify.parsing import (
    CitationSource,
    DoiLookup,
    GrobidClient,
    PreparedFile,
    Skip,
    enrich_reference,
)
from forrt_notify.parsing.document import extract_references


@dataclass(frozen=True)
class CheckOneResult:
    document: SourceDocument | None
    references: int = 0
    findings: list[tuple[Finding, GateDecision]] = field(default_factory=list)
    skipped: str | None = None

    def to_json(self) -> dict[str, Any]:
        if self.skipped is not None:
            return {"skipped": self.skipped}
        return {
            "document": self.document.model_dump(mode="json") if self.document else None,
            "references": self.references,
            "findings": [
                {
                    **finding.model_dump(mode="json"),
                    "gate": {"status": decision.status.value, "reason": decision.reason},
                }
                for finding, decision in self.findings
            ],
        }


def local_document(path: Path) -> SourceDocument:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    sha = digest.hexdigest()[:12]
    return SourceDocument(
        source="local",
        source_id=sha,
        work_family_id=sha,
        work_type=WorkType.PREPRINT,
        title=path.name,
        landing_url=path.resolve().as_uri(),
        published_at=datetime.now(UTC),
    )


def check_one(
    doc: SourceDocument,
    prepared: PreparedFile | Skip,
    *,
    grobid: GrobidClient,
    lookups: Sequence[DoiLookup],
    citations: CitationSource,
    modules: Sequence[CheckModule],
    gating: GatingSettings,
) -> CheckOneResult:
    if isinstance(prepared, Skip):
        return CheckOneResult(doc, skipped=prepared.reason)
    extracted = extract_references(prepared, grobid, None, None)
    if isinstance(extracted, str):
        return CheckOneResult(doc, skipped=extracted)
    raw_refs, _, _ = extracted
    refs = [enrich_reference(r, lookups=lookups, citations=citations) for r in raw_refs]
    by_doi: dict[str, ExtractedReference] = {}
    for ref in refs:
        if (key := normalize_doi(ref.doi)) is not None:
            by_doi.setdefault(key, ref)

    findings: list[tuple[Finding, GateDecision]] = []
    for module in modules:
        module.refresh_reference_data()
        for finding in module.check(doc, refs):
            key = normalize_doi(finding.original_doi)
            source_ref = by_doi.get(key) if key else None
            decision = gate_reference(
                source_ref.raw_citation if source_ref else None,
                finding.original_doi,
                source_ref.match_distance if source_ref else finding.match_distance,
                citations=citations,
                settings=gating,
            )
            findings.append((finding, decision))
    return CheckOneResult(doc, references=len(refs), findings=findings)
