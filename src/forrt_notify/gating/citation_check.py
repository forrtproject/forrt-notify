from forrt_notify.config import GatingSettings
from forrt_notify.gating.validator import GateDecision, gate
from forrt_notify.parsing import (
    CitationSource,
    cites_same_work,
    compute_citation_distance,
    is_separate_notice,
)


def gate_reference(
    raw_citation: str | None,
    doi: str | None,
    match_distance: float | None,
    *,
    citations: CitationSource,
    settings: GatingSettings,
) -> GateDecision:
    """Gate a reference's DOI against the work that Crossref lists under it."""
    same_work: bool | None = None
    separate_notice = False
    formatted = citations.fetch(doi) if raw_citation and doi else None
    if raw_citation and formatted:
        if match_distance is None:
            match_distance = compute_citation_distance(raw_citation, formatted)
        separate_notice = is_separate_notice(raw_citation, formatted)
        same_work = cites_same_work(
            raw_citation, formatted, min_title_similarity=settings.min_title_similarity
        )
    return gate(
        match_distance,
        same_work,
        auto_pass_max=settings.auto_pass_max,
        separate_notice=separate_notice,
    )
