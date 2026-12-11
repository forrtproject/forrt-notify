import time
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
    jaccard_similarity,
    journal_matches,
    name_tokens,
    normalize_text,
    subset_inflation_penalty,
    subset_title_hard_cap,
    title_matches,
    year_within_window,
)

RAW_MIN_FUZZ = 70
RAW_MIN_JACCARD = 0.12
RAW_MIN_SOLR_SCORE = 30.0
STRUCTURED_MIN_SOLR_SCORE = 52.0

_SELECT = ",".join(
    [
        "DOI",
        "title",
        "issued",
        "author",
        "container-title",
        "score",
        "volume",
        "issue",
        "page",
        "published-print",
        "published-online",
    ]
)


def _first_year_from_date_parts(blob: dict[str, Any] | None) -> int | None:
    if not blob:
        return None
    try:
        parts = blob.get("date-parts") or []
        if parts and isinstance(parts[0], list) and parts[0]:
            return int(parts[0][0])
    except (TypeError, ValueError, AttributeError):
        return None
    return None


def _safe_get_issued_year(item: dict[str, Any]) -> int | None:
    journal_issue = item.get("journal-issue") or {}
    for blob in (
        journal_issue.get("published-print"),
        journal_issue.get("published-online"),
        item.get("published-print"),
    ):
        year = _first_year_from_date_parts(blob)
        if year is not None:
            return year
    return _first_year_from_date_parts(item.get("issued"))


def _candidate_author_name_tokens(cand: dict[str, Any]) -> list[str]:
    tokens: list[str] = []
    for a in cand.get("author") or []:
        if not isinstance(a, dict):
            norm = normalize_text(str(a))
            if norm:
                tokens.append(norm)
            continue
        names = [a.get("given"), a.get("family")]
        if not a.get("given") and not a.get("family"):
            names = [a.get("name") or a.get("literal")]
        tokens.extend(name_tokens(n for n in names if n))
    return tokens


def _authors_overlap(cand: dict[str, Any], ref_authors: list[str]) -> bool:
    ref_tokens = name_tokens(ref_authors)
    cand_tokens = _candidate_author_name_tokens(cand)
    if not ref_tokens or not cand_tokens:
        return True
    return bool(set(ref_tokens) & set(cand_tokens))


def _first_title(cand: dict[str, Any]) -> str:
    titles = cand.get("title") or []
    return str(titles[0]) if titles else ""


def _first_container(cand: dict[str, Any]) -> str:
    return str((cand.get("container-title") or [""])[0])


def _score_candidate_sbmv(
    cand: dict[str, Any],
    title: str | None,
    journal: str | None,
    year: int | None,
    authors: list[str] | None,
    volume: str | None = None,
    issue: str | None = None,
    page: str | None = None,
) -> float:
    weights = {"title": 0.45, "authors": 0.2, "journal": 0.15, "year": 0.1, "vip": 0.1}
    scores: dict[str, float] = {}

    ctitle = clean_title_text(_first_title(cand))
    rtitle = clean_title_text(title or "")
    if ctitle and rtitle:
        scores["title"] = float(fuzz.token_set_ratio(ctitle, rtitle))

    if authors:
        ref_tokens = set(name_tokens(authors))
        cand_tokens = set(_candidate_author_name_tokens(cand))
        if ref_tokens and cand_tokens:
            scores["authors"] = 100.0 * len(ref_tokens & cand_tokens) / max(1, len(ref_tokens))

    cjour = _first_container(cand)
    if journal and cjour:
        if journal_matches(cjour, journal):
            scores["journal"] = 100.0
        else:
            scores["journal"] = float(fuzz.token_set_ratio(cjour.lower(), journal.lower()))

    cyear = _safe_get_issued_year(cand)
    if year is not None and cyear is not None:
        diff = abs(year - cyear)
        scores["year"] = 100.0 if diff == 0 else 80.0 if diff == 1 else 0.0

    vip_score = 0.0
    vip_checks = 0
    for ref_value, key in ((volume, "volume"), (issue, "issue"), (page, "page")):
        cand_value = str(cand.get(key) or "")
        if ref_value and cand_value:
            vip_checks += 1
            vip_score += 100.0 if normalize_text(cand_value) == normalize_text(ref_value) else 0.0
    if vip_checks:
        scores["vip"] = vip_score / vip_checks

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


def _build_raw_candidate_doc(cand: dict[str, Any], authors: list[str]) -> str:
    parts: list[str] = []
    for key in ("title", "short-container-title", "container-title"):
        parts.extend(clean_title_text(t) for t in (cand.get(key) or []) if t)
    cand_authors = [a for a in (cand.get("author") or []) if isinstance(a, dict)]
    parts.extend(f"{a.get('given', '')} {a.get('family', '')}".strip() for a in cand_authors if a)
    for a in cand_authors:
        given = (a.get("given") or "").strip()
        family = (a.get("family") or "").strip()
        if given and family:
            parts.append(f"{family} {given}")
            parts.append(f"{given[0]}. {family}")
    parts.extend(authors)
    for key in ("volume", "issue", "page"):
        val = cand.get(key)
        if isinstance(val, list):
            parts.extend(str(x) for x in val if x)
        elif val:
            parts.append(str(val))
    year = _safe_get_issued_year(cand)
    if year:
        parts.append(str(year))
    return " ".join(p for p in parts if p)


def _score_candidate_raw(cand: dict[str, Any], raw_blob: str, authors: list[str]) -> int:
    if not raw_blob:
        return 0
    doc = _build_raw_candidate_doc(cand, authors)
    if not doc:
        return 0
    return int(fuzz.token_set_ratio(doc, raw_blob))


def _raw_candidate_valid(
    cand: dict[str, Any],
    raw_blob: str,
    authors: list[str],
    journal: str | None,
    year: int | None,
) -> bool:
    if _score_candidate_raw(cand, raw_blob, authors) < RAW_MIN_FUZZ:
        return False
    doc = _build_raw_candidate_doc(cand, authors)
    if jaccard_similarity(doc, raw_blob) < RAW_MIN_JACCARD:
        return False
    year_ok, _ = year_within_window(year, _safe_get_issued_year(cand), YEAR_MAX_DIFF)
    if not year_ok:
        return False
    cjour = _first_container(cand)
    if journal and cjour and not journal_matches(cjour, journal):
        return False
    return not (authors and not _authors_overlap(cand, authors))


def _structured_candidate_valid(
    cand: dict[str, Any],
    title: str | None,
    journal: str | None,
    year: int | None,
    authors: list[str],
) -> bool:
    if title and not title_matches(_first_title(cand), title):
        return False
    cjour = _first_container(cand)
    if journal and cjour and not journal_matches(cjour, journal):
        return False
    year_ok, _ = year_within_window(year, _safe_get_issued_year(cand), YEAR_MAX_DIFF)
    if not year_ok:
        return False
    return not (authors and not _authors_overlap(cand, authors))


def _pick_best(
    cands: list[dict[str, Any]],
    title: str | None,
    year: int | None,
    journal: str | None,
    threshold: int,
    raw_blob: str | None = None,
    structured_authors: list[str] | None = None,
    ref_volume: str | None = None,
    ref_issue: str | None = None,
    ref_page: str | None = None,
    raw_search: bool = False,
) -> dict[str, Any] | None:
    authors = structured_authors or []
    best: dict[str, Any] | None = None
    best_score: float = -1

    for c in cands:
        solr_score = c.get("score")
        if raw_blob:
            if solr_score is not None and solr_score < RAW_MIN_SOLR_SCORE:
                continue
            if not _raw_candidate_valid(c, raw_blob, authors, journal, year):
                continue
        else:
            if solr_score is not None and solr_score < STRUCTURED_MIN_SOLR_SCORE:
                continue
            if not _structured_candidate_valid(c, title, journal, year, authors):
                continue
        sc: float
        if solr_score is not None:
            sc = solr_score
        elif raw_blob:
            sc = _score_candidate_raw(c, raw_blob, authors)
        else:
            sc = _score_candidate_sbmv(
                c, title, journal, year, authors, ref_volume, ref_issue, ref_page
            )
        if raw_blob:
            doc = _build_raw_candidate_doc(c, authors)
            penalty = subset_inflation_penalty(raw_blob, doc, min_token_set_ratio=0.0)
            if penalty:
                sc -= min(10.0, penalty)
        if sc > best_score:
            best_score = sc
            best = c

    effective_threshold = threshold if not raw_search else max(15, threshold // 2)
    if best and best_score >= effective_threshold:
        return best
    return None


class CrossrefLookup:
    name = "crossref"

    def __init__(
        self,
        client: httpx.Client,
        *,
        api_base: str,
        mailto: str,
        rows: int = 30,
        threshold: int = 78,
        delay_seconds: float,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._url = f"{api_base.rstrip('/')}/works"
        self._mailto = mailto
        self._rows = rows
        self._threshold = threshold
        self._delay = delay_seconds
        self._sleep = sleep

    def cache_tag(self) -> str:
        return f"v1:t{self._threshold}:r{self._rows}"

    def find_doi(self, query: ReferenceQuery) -> str | None:
        title = (query.title or "").strip()
        raw = (query.raw_citation or "").strip()
        if not title and not raw:
            return None

        raw_mode = not title
        failure: LookupFailed | None = None
        items: list[dict[str, Any]] = []
        if raw_mode:
            items = self._search({"query": raw})
        else:
            try:
                items = self._search(self._structured_params(title, query))
            except LookupFailed as exc:
                failure = exc
            if not items and raw:
                items = self._search({"query": raw})
                raw_mode = True
        if not items:
            if failure:
                raise failure
            return None

        best = _pick_best(
            items,
            title,
            query.year,
            query.journal,
            threshold=self._threshold,
            raw_blob=raw if raw_mode else None,
            structured_authors=list(query.authors),
            ref_volume=query.volume,
            ref_issue=query.issue,
            ref_page=query.page,
            raw_search=raw_mode,
        )
        if not best:
            if failure:
                raise failure
            return None
        doi = normalize_doi(best.get("DOI"))
        if doi is None or not is_storable_doi(doi):
            return None
        return doi

    def _structured_params(self, title: str, query: ReferenceQuery) -> dict[str, str]:
        params = {"query.title": title}
        if query.year is not None:
            y = int(query.year)
            params["filter"] = f"from-pub-date:{y}-01-01,until-pub-date:{y}-12-31"
        if query.journal:
            params["query.container-title"] = query.journal
        author = next((a for a in query.authors if a and a.strip()), None)
        if author:
            params["query.author"] = author
        return params

    def _search(self, extra: dict[str, str]) -> list[dict[str, Any]]:
        params = {**extra, "rows": str(self._rows), "select": _SELECT}
        if self._mailto:
            params["mailto"] = self._mailto
        self._sleep(self._delay)
        response = request_with_retry(
            self._client, "GET", self._url, params=params, sleep=self._sleep
        )
        if response.status_code != 200:
            get_logger().warning("crossref_search_failed", status=response.status_code)
            raise LookupFailed(f"crossref status {response.status_code}")
        try:
            items = (response.json().get("message") or {}).get("items") or []
        except (ValueError, AttributeError):
            get_logger().warning("crossref_unexpected_body")
            raise LookupFailed("{n} unexpected body") from None
        if not isinstance(items, list):
            get_logger().warning("crossref_unexpected_body")
            raise LookupFailed("crossref unexpected body")
        return [i for i in items if isinstance(i, dict)]
