import html
import re
import unicodedata
from dataclasses import dataclass

from rapidfuzz import fuzz

_LINK_RE = re.compile(r"https?://\S+|\b10\.\d{4,9}/\S+", re.IGNORECASE)
_TAG_RE = re.compile(r"</?[a-z][^>]*>", re.IGNORECASE)
_APA_YEAR_RE = re.compile(r"\((\d{4})[^)]*\)\.\s*")
_EDITOR_RE = re.compile(r"\(Eds?\.\)\.?")
_TITLE_END_RE = re.compile(r"(?<=\w|[)'\"’”])[.?!]\s+(?=[A-Z])")
# The optional letter covers "2014a".
_YEAR_RE = re.compile(r"\b(?:1[89]|20)\d\d(?=[a-z]?\b)")
_NOTICE_RE = re.compile(
    r"\b(?:correction|corrigendum|erratum|addendum|retraction|"
    r"expression of concern|comment on|reply to|response to|review of)\b"
)
# Publishers rename the paper itself to "RETRACTED: ..."; a "Retraction: ..." is a separate notice.
_RETRACTED_RE = re.compile(r"^(?:retracted|withdrawn)(?: article| paper| chapter)? ")
_REVIEW_RE = re.compile(r"Choice Reviews|\(Pp\. \d")
_SURNAME_RE = re.compile(r"(?:^|&\s*|\.,\s*)([^,&()]+?),\s")
_MIN_TITLE_CHARS = 10


@dataclass(frozen=True)
class _ApaParts:
    first_author: str
    year: int
    title: str


def _normalise(text: str) -> str:
    text = _LINK_RE.sub(" ", _TAG_RE.sub("", html.unescape(text)))
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain).split())


def _parse_apa(citation: str) -> _ApaParts | None:
    citation = _TAG_RE.sub("", html.unescape(citation))
    year = _APA_YEAR_RE.search(citation)
    if year is None:
        return None
    authors = _EDITOR_RE.sub("", citation[: year.start()])
    title = _TITLE_END_RE.split(_LINK_RE.sub("", citation[year.end() :]).strip(), maxsplit=1)[0]
    return _ApaParts(
        first_author=_normalise(authors.split(",")[0]),
        year=int(year[1]),
        title=_RETRACTED_RE.sub("", _normalise(title)),
    )


def is_separate_notice(raw_citation: str, apa_citation: str) -> bool:
    """Whether `apa_citation` is a correction, review or similar that `raw_citation` lacks."""
    work = _parse_apa(apa_citation)
    raw = _normalise(raw_citation)
    # Crossref lists corrections and comments under nearly the same title as the paper.
    notice = _NOTICE_RE.match(work.title) if work else None
    if notice is not None:
        return notice.group() not in raw
    return work is not None and "review" not in raw and _is_book_review(raw, apa_citation)


def _is_book_review(raw: str, apa_citation: str) -> bool:
    if _REVIEW_RE.search(apa_citation):
        return True
    year = _APA_YEAR_RE.search(apa_citation)
    authors = apa_citation[: year.start()] if year else ""
    names = [_normalise(name) for name in _SURNAME_RE.findall(authors)]
    # A review lists its reviewer first and the book's author after.
    return len(names) >= 2 and f" {names[0]} " not in f" {raw} " and raw.startswith(f"{names[-1]} ")


def cites_same_work(
    raw_citation: str, apa_citation: str, *, min_title_similarity: float = 80
) -> bool:
    """Whether the title, first author and year of `apa_citation` all appear in `raw_citation`."""
    work = _parse_apa(apa_citation)
    raw = _normalise(raw_citation)
    if work is None or len(work.title) < _MIN_TITLE_CHARS or len(raw) < len(work.title):
        return False
    if f" {work.first_author} " not in f" {raw} " and work.first_author:
        return False
    if not any(abs(int(year) - work.year) <= 1 for year in _YEAR_RE.findall(raw)):
        return False
    if is_separate_notice(raw_citation, apa_citation):
        return False
    return fuzz.partial_ratio(work.title, raw) >= min_title_similarity
