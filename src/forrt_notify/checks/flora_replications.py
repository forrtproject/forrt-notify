from pathlib import Path

import httpx
from thefuzz import fuzz

from forrt_notify.checks.flora_data import (
    FloraCsvCache,
    FloraDataUnavailable,
    FloraPair,
    load_flora_csv,
)
from forrt_notify.config import FloraSettings, Settings
from forrt_notify.doi import normalize_doi
from forrt_notify.http import build_client
from forrt_notify.models.schemas import (
    ExtractedReference,
    Finding,
    FindingCategory,
    SourceDocument,
)

SUMMARY = (
    "FLoRA lists a replication attempt of a study cited in this work "
    "that is not in its reference list."
)


def self_dois(doc: SourceDocument) -> set[str]:
    normalised = (normalize_doi(value) for value in [doc.doi, *doc.related_dois])
    return {value for value in normalised if value is not None}


class FloraReplicationsCheck:
    name = "flora_replications"

    def __init__(
        self,
        *,
        settings: FloraSettings,
        cache: FloraCsvCache | None = None,
        client: httpx.Client | None = None,
        pairs: dict[str, list[FloraPair]] | None = None,
    ) -> None:
        self._settings = settings
        self._pairs = pairs
        self._injected = pairs is not None
        self._cache = cache
        self._client = client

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
        self._pairs = pairs

    def check(self, doc: SourceDocument, refs: list[ExtractedReference]) -> list[Finding]:
        if self._pairs is None:
            raise FloraDataUnavailable("FLoRA data not loaded; call refresh_reference_data()")
        normalised = [(ref, normalize_doi(ref.doi)) for ref in refs]
        cited = {doi for _, doi in normalised if doi}
        excluded = self_dois(doc)
        findings: list[Finding] = []
        seen: set[str] = set()
        for ref, doi in sorted(normalised, key=lambda item: item[0].ref_index):
            if not doi or doi in seen:
                continue
            seen.add(doi)
            candidates = self._screen(doc, self._pairs.get(doi, []), excluded)
            if not candidates:
                continue
            uncited = [pair for pair in candidates if pair.doi_r not in cited]
            if not uncited:
                continue
            some_cited = len(uncited) < len(candidates)
            findings.extend(self._finding(ref, pair, some_cited) for pair in uncited)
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

    def _finding(self, ref: ExtractedReference, pair: FloraPair, some_cited: bool) -> Finding:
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
            },
        )


def from_settings(
    settings: Settings, *, client: httpx.Client | None = None
) -> FloraReplicationsCheck:
    return FloraReplicationsCheck(settings=settings.flora, client=client)
