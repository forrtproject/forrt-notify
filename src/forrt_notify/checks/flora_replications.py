from dataclasses import replace
from pathlib import Path

import httpx
from thefuzz import fuzz

from forrt_notify.checks.common import self_dois
from forrt_notify.checks.csv_cache import CsvDataUnavailable
from forrt_notify.checks.flora_api import FloraApiSource, FloraApiUnavailable
from forrt_notify.checks.flora_data import (
    FloraCsvCache,
    FloraDataUnavailable,
    FloraPair,
    load_flora_csv,
)
from forrt_notify.config import FloraSettings, Settings
from forrt_notify.doi import normalize_doi
from forrt_notify.http import TransientHTTPError, build_client
from forrt_notify.logging import get_logger, log_failure
from forrt_notify.models.schemas import (
    ExtractedReference,
    Finding,
    FindingCategory,
    SourceDocument,
)

SUMMARY = (
    "FLoRA lists a replication or reproduction attempt of a study cited in this work "
    "that is not in its reference list."
)

__all__ = ["FloraReplicationsCheck", "from_settings", "self_dois"]


class FloraReplicationsCheck:
    name = "flora_replications"

    def __init__(
        self,
        *,
        settings: FloraSettings,
        cache: FloraCsvCache | None = None,
        client: httpx.Client | None = None,
        pairs: dict[str, list[FloraPair]] | None = None,
        api: FloraApiSource | None = None,
    ) -> None:
        self._settings = settings
        self._pairs = pairs
        self._injected = pairs is not None
        self._cache = cache
        self._client = client
        self._api = api
        self._api_down = False

    def _build_cache(self, client: httpx.Client) -> FloraCsvCache:
        return FloraCsvCache(
            client,
            url=self._settings.csv_url,
            path=Path(self._settings.csv_path),
            ttl_hours=self._settings.csv_ttl_hours,
            timeout_seconds=self._settings.download_timeout_seconds,
            max_bytes=self._settings.max_csv_mb * 1024 * 1024,
        )

    def refresh_reference_data(self) -> None:
        if self._injected:
            return
        try:
            self._pairs = self._load_csv_pairs()
        except Exception as exc:
            if not self._settings.use_api:
                raise
            log_failure(
                get_logger(component="flora"),
                "flora_csv_unavailable",
                exc,
                expected=(CsvDataUnavailable, OSError, httpx.HTTPError, TransientHTTPError),
            )

    def _load_csv_pairs(self) -> dict[str, list[FloraPair]]:
        if self._cache is not None:
            path = self._cache.ensure_fresh()
        elif self._client is not None:
            path = self._build_cache(self._client).ensure_fresh()
        else:
            with build_client(timeout=self._settings.download_timeout_seconds) as client:
                path = self._build_cache(client).ensure_fresh()
        pairs = load_flora_csv(path, replications_only=self._settings.replications_only)
        if not pairs:
            raise FloraDataUnavailable(f"no usable FLoRA pairs in {path}")
        return pairs

    def _lookup_api(self, dois: set[str]) -> dict[str, list[FloraPair]]:
        if self._api is not None:
            return self._api.lookup(dois)
        if self._client is not None:
            return self._build_api(self._client).lookup(dois)
        with build_client(timeout=self._settings.api_timeout_seconds) as client:
            return self._build_api(client).lookup(dois)

    def _build_api(self, client: httpx.Client) -> FloraApiSource:
        return FloraApiSource(
            client,
            api_url=self._settings.api_url,
            batch_size=self._settings.api_batch_size,
            timeout=self._settings.api_timeout_seconds,
            replications_only=self._settings.replications_only,
        )

    def _pairs_for_check(self, cited: set[str]) -> tuple[dict[str, list[FloraPair]], str]:
        if not self._injected and self._settings.use_api and not self._api_down:
            if not cited:
                return {}, "api"
            try:
                return self._with_csv_urls(self._lookup_api(cited)), "api"
            except FloraApiUnavailable as exc:
                self._api_down = True
                get_logger(component="flora").warning(
                    "flora_api_unavailable", error_type=type(exc).__name__
                )
        if self._pairs is None:
            if self._api_down:
                raise FloraDataUnavailable("FLoRA API and CSV are both unavailable")
            raise FloraDataUnavailable("FLoRA data not loaded; call refresh_reference_data()")
        return self._pairs, "csv"

    def _with_csv_urls(self, api_pairs: dict[str, list[FloraPair]]) -> dict[str, list[FloraPair]]:
        if not self._pairs:
            return api_pairs
        urls = {
            (pair.doi_o, pair.doi_r): pair.oa_url_r
            for group in self._pairs.values()
            for pair in group
            if pair.oa_url_r
        }
        return {
            doi: [
                pair
                if pair.oa_url_r
                else replace(pair, oa_url_r=urls.get((pair.doi_o, pair.doi_r)))
                for pair in group
            ]
            for doi, group in api_pairs.items()
        }

    def check(self, doc: SourceDocument, refs: list[ExtractedReference]) -> list[Finding]:
        normalised = [(ref, normalize_doi(ref.doi)) for ref in refs]
        cited = {doi for _, doi in normalised if doi}
        pairs_by_doi, source = self._pairs_for_check(cited)
        excluded = self_dois(doc)
        findings: list[Finding] = []
        seen: set[str] = set()
        for ref, doi in sorted(normalised, key=lambda item: item[0].ref_index):
            if not doi or doi in seen:
                continue
            seen.add(doi)
            candidates = self._screen(doc, pairs_by_doi.get(doi, []), excluded)
            if not candidates:
                continue
            uncited = [pair for pair in candidates if pair.doi_r not in cited]
            if not uncited:
                continue
            some_cited = len(uncited) < len(candidates)
            findings.extend(self._finding(ref, pair, some_cited, source) for pair in uncited)
        return findings

    def _screen(
        self, doc: SourceDocument, pairs: list[FloraPair], excluded: set[str]
    ) -> list[FloraPair]:
        kept: dict[str, FloraPair] = {}
        for pair in pairs:
            if pair.doi_r is None or pair.doi_r in excluded or pair.doi_r in kept:
                continue
            if self._same_title(doc.title, pair.title_r):
                continue
            kept[pair.doi_r] = pair
        return list(kept.values())

    def _same_title(self, title: str, other: str | None) -> bool:
        if not title or not other:
            return False
        return bool(fuzz.token_set_ratio(title, other) >= self._settings.title_guard_ratio)

    def _finding(
        self, ref: ExtractedReference, pair: FloraPair, some_cited: bool, source: str
    ) -> Finding:
        assert pair.doi_r is not None
        return Finding(
            check_module=self.name,
            category=FindingCategory.UNCITED_REPLICATION,
            original_doi=pair.doi_o,
            original_citation=pair.apa_ref_o or ref.raw_citation,
            evidence_doi=pair.doi_r,
            evidence_url=pair.oa_url_r or f"https://doi.org/{pair.doi_r}",
            summary=SUMMARY,
            confidence="ungated",
            match_distance=ref.match_distance,
            payload={
                "outcome": pair.outcome,
                "apa_ref_r": pair.apa_ref_r,
                "title_r": pair.title_r,
                "oa_url_r": pair.oa_url_r,
                "atlas_url": self._settings.atlas_url,
                "some_replications_cited": some_cited,
                "type": pair.type,
                "source": source,
            },
        )


def from_settings(
    settings: Settings, *, client: httpx.Client | None = None
) -> FloraReplicationsCheck:
    return FloraReplicationsCheck(settings=settings.flora, client=client)
