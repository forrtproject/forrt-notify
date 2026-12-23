import re
import time
import unicodedata
from collections.abc import Callable
from typing import Any

import httpx
from thefuzz import fuzz

from forrt_notify.doi import is_storable_doi, normalize_doi
from forrt_notify.http import request_with_retry
from forrt_notify.logging import get_logger
from forrt_notify.parsing.matching import (
    YEAR_MAX_DIFF,
    LookupFailed,
    ReferenceQuery,
    clean_title_text,
    journal_matches,
    name_tokens,
    subset_inflation_penalty,
    subset_title_hard_cap,
    title_matches,
    year_within_window,
)

_PUNCT_FIX = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "“": '"',
        "”": '"',
        "–": "-",
        "—": "-",
        " ": " ",
    }
)
_WS = re.compile(r"\s+")


def _asciify(text: str) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text.translate(_PUNCT_FIX))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _norm(value: Any) -> str:
    if not value:
        return ""
    return _WS.sub(" ", _asciify(str(value)).strip().lower())


def _candidate_author_name_tokens(cand: dict[str, Any]) -> list[str]:
    names = [
        (a.get("author") or {}).get("display_name") or ""
        for a in cand.get("authorships") or []
        if isinstance(a, dict)
    ]
    return name_tokens(names)


def _authors_overlap(cand: dict[str, Any], ref_authors: list[str]) -> bool:
    ref_tokens = name_tokens(ref_authors)
    cand_tokens = _candidate_author_name_tokens(cand)
    if not ref_tokens or not cand_tokens:
        return True
    return bool(set(ref_tokens) & set(cand_tokens))


def _safe_publication_year(cand: dict[str, Any]) -> int | None:
    try:
        year = cand.get("publication_year")
        return int(year) if year is not None else None
    except (TypeError, ValueError):
        return None


def _candidate_journal(cand: dict[str, Any]) -> str:
    source = (cand.get("primary_location") or {}).get("source") or {}
    return str(source.get("display_name") or "")


def _structured_candidate_valid(
    cand: dict[str, Any],
    title: str | None,
    journal: str | None,
    year: int | None,
    authors: list[str],
) -> bool:
    ctitle = clean_title_text(cand.get("title") or "")
    rtitle = clean_title_text(title or "")
    if title and not title_matches(ctitle, rtitle):
        return False
    cjour = _candidate_journal(cand)
    if journal and cjour and not journal_matches(cjour, journal):
        return False
    year_ok, _ = year_within_window(year, _safe_publication_year(cand), YEAR_MAX_DIFF)
    if not year_ok:
        return False
    return not (authors and not _authors_overlap(cand, authors))


def _score_candidate_sbmv(
    cand: dict[str, Any],
    title: str | None,
    journal: str | None,
    year: int | None,
    authors: list[str],
) -> float:
    weights = {"title": 0.5, "authors": 0.2, "journal": 0.15, "year": 0.15}
    scores: dict[str, float] = {}

    ctitle = clean_title_text(cand.get("title") or "")
    rtitle = clean_title_text(title or "")
    if ctitle and rtitle:
        scores["title"] = float(fuzz.token_set_ratio(ctitle, rtitle))

    if authors:
        ref_tokens = set(name_tokens(authors))
        cand_tokens = set(_candidate_author_name_tokens(cand))
        if ref_tokens and cand_tokens:
            scores["authors"] = 100.0 * len(ref_tokens & cand_tokens) / max(1, len(ref_tokens))

    cjour = _candidate_journal(cand)
    if journal and cjour:
        if journal_matches(cjour, journal):
            scores["journal"] = 100.0
        else:
            scores["journal"] = float(fuzz.token_set_ratio(cjour.lower(), journal.lower()))

    cyear = _safe_publication_year(cand)
    if year is not None and cyear is not None:
        year_ok, diff = year_within_window(year, cyear, YEAR_MAX_DIFF)
        if year_ok:
            scores["year"] = 100.0 if diff == 0 else 80.0
        else:
            scores["year"] = 0.0

    total_weight = sum(weights[k] for k in scores)
    if total_weight == 0:
        return 0.0
    score = sum(weights[k] * v for k, v in scores.items()) / total_weight

    penalty = subset_inflation_penalty(rtitle, ctitle, min_token_set_ratio=99.0)
    if penalty:
        score -= penalty
    cap = subset_title_hard_cap(rtitle, ctitle, max_score=88.0)
    if cap is not None and score > cap:
        score = cap
    return score


def _pick_best(
    title: str,
    year: int | None,
    journal: str | None,
    authors: list[str],
    candidates: list[dict[str, Any]],
    threshold: int,
) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    best_score = -1.0
    best_rel = -1.0

    for cand in candidates:
        if not _structured_candidate_valid(cand, title, journal, year, authors):
            continue
        score = _score_candidate_sbmv(cand, title, journal, year, authors)
        rel = cand.get("relevance_score")
        if score > best_score or (score == best_score and rel is not None and rel > best_rel):
            best = cand
            best_score = score
            best_rel = rel if rel is not None else best_rel

    if best and best_score >= float(threshold):
        return best
    return None


class OpenAlexLookup:
    name = "openalex"

    def __init__(
        self,
        client: httpx.Client,
        *,
        api_base: str,
        mailto: str,
        api_key: str,
        per_page: int = 5,
        threshold: int = 78,
        delay_seconds: float,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._url = f"{api_base.rstrip('/')}/works"
        self._mailto = mailto
        self._api_key = api_key
        self._per_page = per_page
        self._threshold = threshold
        self._delay = delay_seconds
        self._sleep = sleep

    def cache_tag(self) -> str:
        return f"v1:t{self._threshold}:p{self._per_page}"

    def find_doi(self, query: ReferenceQuery) -> str | None:
        title = (query.title or "").strip()
        if not title:
            return None

        search_title = _WS.sub(" ", _norm(title).replace(",", " ")).strip()
        failure: LookupFailed | None = None
        candidates: list[dict[str, Any]] = []
        try:
            candidates = self._fetch(search_title, query.year)
        except LookupFailed as exc:
            failure = exc
        if not candidates:
            candidates = self._fetch(search_title, None)
        if not candidates:
            if failure:
                raise failure
            return None

        best = _pick_best(
            title,
            query.year,
            query.journal,
            list(query.authors),
            candidates,
            self._threshold,
        )
        if not best:
            if failure:
                raise failure
            return None
        doi = normalize_doi(best.get("doi"))
        if doi is None or not is_storable_doi(doi):
            return None
        return doi

    def _fetch(self, title: str, year: int | None) -> list[dict[str, Any]]:
        filters = [f"title.search:{title}"]
        if year:
            filters += [f"from_publication_date:{year}-01-01", f"to_publication_date:{year}-12-31"]
        params = {
            "filter": ",".join(filters),
            "per_page": str(self._per_page),
            "sort": "relevance_score:desc",
        }
        if self._mailto:
            params["mailto"] = self._mailto
        if self._api_key:
            params["api_key"] = self._api_key
        self._sleep(self._delay)
        response = request_with_retry(
            self._client, "GET", self._url, params=params, sleep=self._sleep
        )
        if response.status_code != 200:
            get_logger().warning("openalex_search_failed", status=response.status_code)
            raise LookupFailed(f"openalex status {response.status_code}")
        try:
            results = response.json().get("results") or []
        except (ValueError, AttributeError):
            get_logger().warning("openalex_unexpected_body")
            raise LookupFailed("openalex unexpected body") from None
        if not isinstance(results, list):
            get_logger().warning("openalex_unexpected_body")
            raise LookupFailed("openalex unexpected body")
        return [r for r in results if isinstance(r, dict)]
