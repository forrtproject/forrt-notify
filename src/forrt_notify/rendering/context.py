import re
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from forrt_notify.config import NotificationSettings
from forrt_notify.models.schemas import Finding, FindingCategory, SourceDocument, WorkType

_PROVIDER_NAMES = {
    "osf": "OSF Preprints",
    "psyarxiv": "PsyArXiv",
    "psycharchives": "PsychArchives",
    "socarxiv": "SocArXiv",
    "edarxiv": "EdArXiv",
    "metaarxiv": "MetaArXiv",
    "mediarxiv": "MediarXiv",
    "africarxiv": "AfricArXiv",
    "arabixiv": "Arabixiv",
    "biohackrxiv": "BioHackrXiv",
    "eartharxiv": "EarthArXiv",
    "ecoevorxiv": "EcoEvoRxiv",
    "frenxiv": "Frenxiv",
    "inarxiv": "INArxiv",
    "marxiv": "MarXiv",
    "sportrxiv": "SportRxiv",
    "thesiscommons": "Thesis Commons",
}

_UNSAFE_URL_CHARS = {"(": "%28", ")": "%29", " ": "%20", "<": "%3C", ">": "%3E", '"': "%22"}

RETRACTION = "retraction"
EXPRESSION_OF_CONCERN = "expression_of_concern"

REPLICATION = "replication"
REPRODUCTION = "reproduction"


def doi_url(doi: str) -> str:
    return "https://doi.org/" + urllib.parse.quote(doi, safe="/:;.-_")


def safe_url(url: str) -> str:
    return "".join(_UNSAFE_URL_CHARS.get(ch, ch) for ch in url)


def strip_doi(text: str, doi: str) -> str:
    if not doi or not text:
        return text
    text = re.sub(r"https?://(?:dx\.)?doi\.org/\S*", "", text, flags=re.IGNORECASE)
    doi_pat = re.escape(doi).replace("/", r"/\s*")
    text = re.sub(r"\bDOI:\s*" + doi_pat, "", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<!\S)" + doi_pat + r"\.?(?!\S)", "", text, flags=re.IGNORECASE)
    return text.rstrip(". ").rstrip()


def server_name(provider: str | None) -> str:
    if not provider:
        return "OSF Preprints"
    return _PROVIDER_NAMES.get(provider.lower(), provider)


def work_label(doc: SourceDocument) -> str:
    if doc.work_type is WorkType.STAGE1_RR:
        return "Stage 1 Registered Report on PCI Registered Reports"
    if doc.work_type is WorkType.PREREGISTRATION:
        return "OSF registration"
    return f"{server_name(doc.provider)} preprint"


def build_subject(
    n_retractions: int,
    n_eoc: int,
    n_replications: int,
    n_cited_originals: int,
    label: str,
    evidence_kinds: str = REPLICATION,
) -> str:
    if n_retractions and n_eoc:
        notices = "Retraction notices and expressions of concern"
    elif n_retractions:
        notices = "A retraction notice" if n_retractions == 1 else "Retraction notices"
    elif n_eoc:
        notices = "An expression of concern" if n_eoc == 1 else "Expressions of concern"
    else:
        notices = ""
    replications = (
        f"A {evidence_kinds} attempt"
        if n_replications == 1
        else f"{evidence_kinds.capitalize()} attempts"
    )
    if notices and n_replications:
        phrase = f"{notices} and {evidence_kinds} evidence"
    else:
        phrase = notices or replications
    target = "a citation" if n_cited_originals == 1 else "citations"
    return f"{phrase} related to {target} in your {label}"


@dataclass
class NoticeEntry:
    citation: str
    doi: str
    doi_url: str
    kind: str
    notice_doi: str
    notice_url: str
    date: str | None


@dataclass
class ReplicationEntry:
    reference: str
    doi: str
    doi_url: str
    oa_url: str | None
    outcome: str | None
    kind: str


@dataclass
class OriginalEntry:
    citation: str
    doi: str
    doi_url: str
    replications: list[ReplicationEntry] = field(default_factory=list)


@dataclass
class NotificationContext:
    subject: str
    greeting: str
    title: str
    work_label: str
    server: str
    notices: list[NoticeEntry]
    originals: list[OriginalEntry]
    evidence_kinds: str
    some_replications_cited: bool
    atlas_url: str | None
    feedback_helpful_url: str
    feedback_not_helpful_url: str
    feedback_already_aware_url: str
    feedback_report_error_url: str
    unsubscribe_url: str
    privacy_url: str
    project_url: str


def _notice_entry(finding: Finding) -> NoticeEntry:
    evidence = finding.evidence_doi or ""
    kind = (
        EXPRESSION_OF_CONCERN
        if finding.category is FindingCategory.CITED_EXPRESSION_OF_CONCERN
        else RETRACTION
    )
    return NoticeEntry(
        citation=strip_doi(finding.original_citation, finding.original_doi),
        doi=finding.original_doi,
        doi_url=doi_url(finding.original_doi),
        kind=kind,
        notice_doi=evidence,
        notice_url=doi_url(evidence),
        date=finding.payload.get("notice_date"),
    )


def _is_doi_link(url: str, doi: str, doi_url_r: str | None) -> bool:
    candidates = {doi_url(doi).lower(), f"https://doi.org/{doi}".lower()}
    if doi_url_r:
        candidates.add(doi_url_r.lower())
    return url.strip().rstrip("/").lower() in candidates


def _evidence_kind(payload: dict[str, Any]) -> str:
    return REPRODUCTION if payload.get("type") == REPRODUCTION else REPLICATION


def _evidence_kinds(payloads: Sequence[dict[str, Any]]) -> str:
    found = {_evidence_kind(payload) for payload in payloads}
    return " and ".join(kind for kind in (REPLICATION, REPRODUCTION) if kind in found)


def _outcome_label(outcome: str | None, kind: str) -> str | None:
    # FLoRA reports reproductions as "<computation>, <robustness>".
    if outcome is None or kind != REPRODUCTION or ", " not in outcome:
        return outcome
    computation, robustness = outcome.split(", ", 1)
    if computation == "not checked":
        computation = "computation not checked"
    if robustness == "not checked":
        robustness = "robustness not checked"
    return f"{computation}, {robustness}"


def _replication_entry(finding: Finding) -> ReplicationEntry:
    payload = finding.payload
    doi = finding.evidence_doi or ""
    kind = _evidence_kind(payload)
    reference = payload.get("apa_ref_r") or payload.get("title_r") or doi
    oa_url = payload.get("oa_url_r")
    if oa_url and _is_doi_link(oa_url, doi, payload.get("doi_url_r")):
        oa_url = None
    return ReplicationEntry(
        reference=reference if reference == doi else strip_doi(reference, doi),
        doi=doi,
        doi_url=doi_url(doi),
        oa_url=safe_url(oa_url) if oa_url else None,
        outcome=_outcome_label(payload["outcome"], kind),
        kind=kind,
    )


def build_context(
    doc: SourceDocument, findings: Sequence[Finding], settings: NotificationSettings
) -> NotificationContext:
    notices: list[NoticeEntry] = []
    originals: dict[str, OriginalEntry] = {}
    flora_payloads: list[dict[str, Any]] = []
    for finding in findings:
        if finding.check_module == "retractions":
            notices.append(_notice_entry(finding))
        elif finding.check_module == "flora_replications":
            flora_payloads.append(finding.payload)
            entry = originals.setdefault(
                finding.original_doi,
                OriginalEntry(
                    citation=strip_doi(finding.original_citation, finding.original_doi),
                    doi=finding.original_doi,
                    doi_url=doi_url(finding.original_doi),
                ),
            )
            entry.replications.append(_replication_entry(finding))
        else:
            raise ValueError(f"unknown check_module: {finding.check_module!r}")

    n_retractions = sum(n.kind == RETRACTION for n in notices)
    n_eoc = len(notices) - n_retractions
    n_replications = sum(len(o.replications) for o in originals.values())
    cited = {n.doi for n in notices} | set(originals)
    label = work_label(doc)
    evidence_kinds = _evidence_kinds(flora_payloads)

    base = settings.feedback_base_url.rstrip("/")
    server_id = urllib.parse.quote(doc.provider or doc.source, safe="")
    card = "singular" if len(cited) == 1 else "multiple"

    def feedback(choice: str) -> str:
        if not base:
            return ""
        sep = "&" if "?" in base else "?"
        return safe_url(f"{base}{sep}email_choice={choice}&server_id={server_id}")

    return NotificationContext(
        subject=build_subject(
            n_retractions, n_eoc, n_replications, len(cited), label, evidence_kinds
        ),
        greeting=settings.greeting,
        title=doc.title,
        work_label=label,
        server=server_name(doc.provider),
        notices=notices,
        originals=list(originals.values()),
        evidence_kinds=evidence_kinds,
        some_replications_cited=any(p["some_replications_cited"] for p in flora_payloads),
        atlas_url=safe_url(flora_payloads[0]["atlas_url"]) if flora_payloads else None,
        feedback_helpful_url=feedback(f"helpful_{card}"),
        feedback_not_helpful_url=feedback(f"not_helpful_{card}"),
        feedback_already_aware_url=feedback("already_aware"),
        feedback_report_error_url=feedback(f"report_error_{card}"),
        unsubscribe_url=safe_url(settings.unsubscribe_url),
        privacy_url=safe_url(settings.privacy_url),
        project_url=safe_url(settings.project_url),
    )
