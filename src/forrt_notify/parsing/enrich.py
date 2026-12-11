from collections.abc import Sequence
from typing import Protocol

from forrt_notify.doi import is_storable_doi, normalize_doi
from forrt_notify.models.schemas import ExtractedReference
from forrt_notify.parsing.citation_distance import compute_citation_distance
from forrt_notify.parsing.matching import (
    DoiLookup,
    LookupFailed,
    ReferenceQuery,
    extract_year_from_raw,
)
from forrt_notify.parsing.raw_dois import reconcile_doi


class CitationSource(Protocol):
    def fetch(self, doi: str) -> str | None: ...


def build_query(ref: ExtractedReference) -> ReferenceQuery:
    return ReferenceQuery(
        raw_citation=ref.raw_citation,
        title=ref.title,
        authors=tuple(ref.authors),
        year=extract_year_from_raw(ref.raw_citation) or ref.year,
    )


def enrich_reference(
    ref: ExtractedReference,
    *,
    lookups: Sequence[DoiLookup],
    citations: CitationSource,
) -> ExtractedReference:
    doi, source = reconcile_doi(ref.doi, ref.doi_source, ref.raw_citation)
    if doi is None:
        query = build_query(ref)
        for lookup in lookups:
            try:
                found = _valid_doi(lookup.find_doi(query))
            except LookupFailed:
                continue
            if found:
                doi, source = found, lookup.name
                break
    distance = None
    if doi is not None and source != "raw":
        formatted = citations.fetch(doi)
        if formatted:
            distance = compute_citation_distance(ref.raw_citation, formatted)
    return ref.model_copy(update={"doi": doi, "doi_source": source, "match_distance": distance})


def _valid_doi(value: str | None) -> str | None:
    doi = normalize_doi(value)
    if doi is None or not is_storable_doi(doi):
        return None
    return doi
