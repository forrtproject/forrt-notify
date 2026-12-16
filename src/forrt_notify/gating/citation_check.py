from forrt_notify.config import GatingSettings
from forrt_notify.gating.validator import GateDecision, gate
from forrt_notify.parsing import CitationSource, cites_same_work, compute_citation_distance


def gate_reference(
    raw_citation: str | None,
    doi: str | None,
    match_distance: float | None,
    *,
    citations: CitationSource,
    settings: GatingSettings,
) -> GateDecision:
    """Gate a reference's DOI, looking the work up only when the stored distance is not enough."""
    same_work: bool | None = None
    close = match_distance is not None and match_distance <= settings.auto_pass_max
    if not close and raw_citation and doi:
        formatted = citations.fetch(doi)
        if formatted:
            match_distance = compute_citation_distance(raw_citation, formatted)
            same_work = cites_same_work(
                raw_citation, formatted, min_title_similarity=settings.min_title_similarity
            )
    return gate(match_distance, same_work, auto_pass_max=settings.auto_pass_max)
