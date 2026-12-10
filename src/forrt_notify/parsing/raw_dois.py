import re

from forrt_notify.doi import is_storable_doi, normalize_doi

_RAW_DOI_RE = re.compile(r"10\.[0-9]{4,9}/\S+", re.IGNORECASE)
_MIN_SUFFIX_LENGTH = 6


def extract_dois(raw_citation: str) -> list[str]:
    dois: list[str] = []
    for match in _RAW_DOI_RE.finditer(raw_citation):
        doi = normalize_doi(match.group(0))
        if doi and doi not in dois and _is_plausible(doi):
            dois.append(doi)
    return dois


def reconcile_doi(
    doi: str | None, doi_source: str | None, raw_citation: str
) -> tuple[str | None, str | None]:
    raw_dois = extract_dois(raw_citation)
    if doi is None:
        return (raw_dois[0], "raw") if len(raw_dois) == 1 else (None, None)
    if raw_dois and doi not in raw_dois:
        return (raw_dois[0], "raw") if len(raw_dois) == 1 else (None, None)
    return doi, doi_source


def _is_plausible(doi: str) -> bool:
    if not is_storable_doi(doi):
        return False
    suffix = doi.split("/", 1)[1]
    return (
        len(suffix) >= _MIN_SUFFIX_LENGTH
        and not suffix.endswith(("-", ".", "/"))
        and suffix[-1].isalnum()
    )
