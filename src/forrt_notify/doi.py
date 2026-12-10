import contextlib
import re
from urllib.parse import unquote

_URL_QUERY_OR_FRAGMENT = re.compile(r"\?.*$|#.+$", re.DOTALL)
_ZERO_WIDTH = re.compile("[​-‍﻿]")
_LEADING_WRAPPERS = "([{"
_TRAILING_PUNCTUATION = ".,;:"
_PAIRS = {")": "(", "]": "[", "}": "{"}

MAX_DOI_LENGTH = 255

_DOI_PREFIXES = (
    "https://doi.org/",
    "http://doi.org/",
    "https://dx.doi.org/",
    "http://dx.doi.org/",
    "doi:",
    "info:doi/",
)


def normalize_doi(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    doi = _ZERO_WIDTH.sub("", value).strip()

    if "%" in doi:
        with contextlib.suppress(UnicodeDecodeError):
            doi = unquote(doi, errors="strict")

    for prefix in _DOI_PREFIXES:
        if doi.lower().startswith(prefix):
            doi = doi[len(prefix) :]
            break

    doi = _URL_QUERY_OR_FRAGMENT.sub("", doi)
    doi = _strip_wrapping(doi)

    if not re.match(r"^10\.\d{4,}", doi):
        return None

    # PubMed prints legacy APA DOIs with a doubled slash after the registrant.
    doi = re.sub(r"^(10\.\d{4,})/{2,}", r"\1/", doi)

    # A signed number after the slash is a coordinate pair, not a DOI suffix.
    if re.match(r"^10\.\d{4,}(?:\.\d+)*/[-+−]\d", doi):
        return None

    return doi.lower()


def is_storable_doi(doi: str) -> bool:
    return len(doi) <= MAX_DOI_LENGTH and not any(c.isspace() for c in doi)


def _strip_wrapping(doi: str) -> str:
    doi = doi.lstrip(_LEADING_WRAPPERS)
    while doi:
        last = doi[-1]
        unbalanced = last in _PAIRS and doi.count(last) > doi.count(_PAIRS[last])
        if last in _TRAILING_PUNCTUATION or unbalanced:
            doi = doi[:-1]
        else:
            break
    return doi
