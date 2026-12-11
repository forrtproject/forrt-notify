import html
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from thefuzz import fuzz

TITLE_MIN_RATIO = 88
YEAR_MAX_DIFF = 1

_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")
_PAREN_YEAR_RE = re.compile(r"\((19|20)\d{2}\)")
_TAG_RE = re.compile(r"<[^>]+>")

_GENERIC_EXTRA = frozenset(
    {
        "proceedings",
        "conference",
        "symposium",
        "workshop",
        "meeting",
        "international",
        "annual",
        "edition",
        "volume",
        "vol",
        "series",
        "lecture",
        "notes",
        "springer",
        "acm",
        "ieee",
    }
)


@dataclass(frozen=True)
class ReferenceQuery:
    raw_citation: str
    title: str | None = None
    authors: tuple[str, ...] = ()
    year: int | None = None
    journal: str | None = None
    volume: str | None = None
    issue: str | None = None
    page: str | None = None


class LookupFailed(Exception):
    pass


class DoiLookup(Protocol):
    name: str

    def find_doi(self, query: ReferenceQuery) -> str | None: ...

    def cache_tag(self) -> str: ...


def year_within_window(
    ref_year: int | None, cand_year: int | None, max_diff: int
) -> tuple[bool, int | None]:
    if ref_year is None or cand_year is None:
        return True, None
    diff = abs(ref_year - cand_year)
    return diff <= max_diff, diff


def extract_year_from_raw(raw: str) -> int | None:
    if not raw:
        return None
    paren = _PAREN_YEAR_RE.search(raw)
    if paren:
        return int(paren.group(0).strip("()"))
    last = None
    for match in _YEAR_RE.finditer(raw):
        last = match.group(0)
    return int(last) if last else None


def clean_title_text(text: str) -> str:
    if not text:
        return ""
    cleaned = _TAG_RE.sub(" ", html.unescape(text))
    return " ".join(cleaned.split()).strip()


def normalize_text(value: str | None) -> str:
    if value is None:
        return ""
    return re.sub(r"[^a-z0-9]+", "", html.unescape(value).lower())


def tokenize_simple(text: str | None) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def jaccard_similarity(a: str, b: str) -> float:
    aset = set(tokenize_simple(a))
    bset = set(tokenize_simple(b))
    if not aset and not bset:
        return 0.0
    return len(aset & bset) / max(1, len(aset | bset))


def journal_matches(cand_journal: str, ref_journal: str, fuzz_threshold: int = 94) -> bool:
    if not cand_journal or not ref_journal:
        return False
    if normalize_text(cand_journal) == normalize_text(ref_journal):
        return True
    return bool(fuzz.token_set_ratio(cand_journal.lower(), ref_journal.lower()) >= fuzz_threshold)


def title_matches(cand_title: str | None, ref_title: str | None) -> bool:
    if not cand_title or not ref_title:
        return not ref_title
    ref_clean = clean_title_text(ref_title)
    cand_clean = clean_title_text(cand_title)
    if not ref_clean or not cand_clean:
        return not ref_title
    ref_tokens = set(tokenize_simple(ref_clean))
    cand_tokens = set(tokenize_simple(cand_clean))
    size_ratio = (
        min(len(ref_tokens), len(cand_tokens)) / max(len(ref_tokens), len(cand_tokens))
        if ref_tokens and cand_tokens
        else 0.0
    )
    cand_subset = cand_tokens < ref_tokens if ref_tokens and cand_tokens else False
    if cand_subset and len(cand_tokens) <= 2 and size_ratio < 0.5:
        return False
    return bool(fuzz.token_set_ratio(cand_clean, ref_clean) >= TITLE_MIN_RATIO)


def name_tokens(authors: Iterable[str]) -> list[str]:
    tokens: list[str] = []
    for raw in authors:
        if not raw:
            continue
        for part in re.sub(r"[,.;]", " ", raw).split():
            norm = normalize_text(part)
            if norm:
                tokens.append(norm)
    return tokens


def subset_inflation_penalty(ref_text: str, cand_text: str, *, min_token_set_ratio: float) -> float:
    if not ref_text or not cand_text:
        return 0.0
    if fuzz.token_set_ratio(ref_text, cand_text) < min_token_set_ratio:
        return 0.0
    token_sort_ratio = fuzz.token_sort_ratio(ref_text, cand_text)
    ref_tokens = set(tokenize_simple(ref_text))
    cand_tokens = set(tokenize_simple(cand_text))
    if not ref_tokens or not cand_tokens:
        return 0.0

    ref_subset = ref_tokens < cand_tokens
    cand_subset = cand_tokens < ref_tokens
    size_ratio = min(len(ref_tokens), len(cand_tokens)) / max(len(ref_tokens), len(cand_tokens))
    penalty = 0.0

    if ref_subset and size_ratio < 0.80 and token_sort_ratio < 95:
        penalty += min(18.0, (0.80 - size_ratio) * 60.0)
    if cand_subset and size_ratio < 0.70 and token_sort_ratio < 92:
        penalty += min(12.0, (0.70 - size_ratio) * 50.0)

    extra: set[str] = set()
    if ref_subset:
        extra = cand_tokens - ref_tokens
    elif cand_subset:
        extra = ref_tokens - cand_tokens
    if extra:
        generic_ratio = len(extra & _GENERIC_EXTRA) / len(extra)
        if len(extra) >= 3 and generic_ratio >= 0.40:
            penalty += 6.0
    return penalty


def subset_title_hard_cap(ref_text: str, cand_text: str, max_score: float) -> float | None:
    if not ref_text or not cand_text:
        return None
    if fuzz.token_set_ratio(ref_text, cand_text) < 99:
        return None
    token_sort_ratio = fuzz.token_sort_ratio(ref_text, cand_text)
    ref_tokens = set(tokenize_simple(ref_text))
    cand_tokens = set(tokenize_simple(cand_text))
    if not ref_tokens or not cand_tokens:
        return None
    ref_subset = ref_tokens < cand_tokens
    size_ratio = min(len(ref_tokens), len(cand_tokens)) / max(len(ref_tokens), len(cand_tokens))
    if ref_subset and size_ratio < 0.85 and token_sort_ratio < 95:
        return max_score
    return None
