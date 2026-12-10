from pathlib import Path

import httpx

from forrt_notify.checks.common import self_dois
from forrt_notify.checks.csv_cache import CsvCache
from forrt_notify.checks.retraction_data import (
    RETRACTION,
    RetractionDataUnavailable,
    RetractionStatus,
    load_retraction_statuses,
)
from forrt_notify.config import RetractionsSettings, Settings
from forrt_notify.doi import normalize_doi
from forrt_notify.http import build_client
from forrt_notify.models.schemas import (
    ExtractedReference,
    Finding,
    FindingCategory,
    SourceDocument,
)

SUMMARIES = {
    FindingCategory.CITED_RETRACTION: (
        "A work cited in this document has a retraction notice that is not in its reference list."
    ),
    FindingCategory.CITED_EXPRESSION_OF_CONCERN: (
        "A work cited in this document has an expression of concern "
        "that is not in its reference list."
    ),
}
REQUIRED_COLUMNS = ("RetractionNature", "RetractionDate", "RetractionDOI", "OriginalPaperDOI")


class RetractionsCheck:
    name = "retractions"

    def __init__(
        self,
        *,
        settings: RetractionsSettings,
        client: httpx.Client | None = None,
        statuses: dict[str, RetractionStatus] | None = None,
    ) -> None:
        self._settings = settings
        self._statuses = statuses
        self._injected = statuses is not None
        self._client = client

    def _build_cache(self, client: httpx.Client) -> CsvCache:
        return CsvCache(
            client,
            url=self._settings.csv_url,
            path=Path(self._settings.csv_path),
            ttl_hours=self._settings.csv_ttl_hours,
            timeout_seconds=self._settings.download_timeout_seconds,
            max_bytes=self._settings.max_csv_mb * 1024 * 1024,
            required_columns=REQUIRED_COLUMNS,
            unavailable=RetractionDataUnavailable,
            name="retraction_watch",
        )

    def refresh_reference_data(self) -> None:
        if self._injected:
            return
        if self._client is not None:
            path = self._build_cache(self._client).ensure_fresh()
        else:
            with build_client(timeout=self._settings.download_timeout_seconds) as client:
                path = self._build_cache(client).ensure_fresh()
        statuses = load_retraction_statuses(path)
        if not statuses:
            raise RetractionDataUnavailable(f"no usable retraction statuses in {path}")
        self._statuses = statuses

    def check(self, doc: SourceDocument, refs: list[ExtractedReference]) -> list[Finding]:
        if self._statuses is None:
            raise RetractionDataUnavailable(
                "retraction data not loaded; call refresh_reference_data()"
            )
        normalised = [(ref, normalize_doi(ref.doi)) for ref in refs]
        cited = {doi for _, doi in normalised if doi}
        excluded = self_dois(doc)
        findings: list[Finding] = []
        seen: set[str] = set()
        for ref, doi in sorted(normalised, key=lambda item: item[0].ref_index):
            if not doi or doi in seen:
                continue
            seen.add(doi)
            status = self._statuses.get(doi)
            if status is None:
                continue
            if doi in excluded or status.notice_doi in excluded:
                continue
            # In-place retractions share the paper's own DOI, so citing it is not citing a notice.
            if status.notice_doi != doi and status.notice_doi in cited:
                continue
            findings.append(self._finding(ref, doi, status))
        return findings

    def _finding(self, ref: ExtractedReference, doi: str, status: RetractionStatus) -> Finding:
        category = (
            FindingCategory.CITED_RETRACTION
            if status.nature == RETRACTION
            else FindingCategory.CITED_EXPRESSION_OF_CONCERN
        )
        return Finding(
            check_module=self.name,
            category=category,
            original_doi=doi,
            original_citation=ref.raw_citation,
            evidence_doi=status.notice_doi,
            evidence_url=f"https://doi.org/{status.notice_doi}",
            summary=SUMMARIES[category],
            confidence="ungated",
            match_distance=ref.match_distance,
            payload={
                "nature": status.nature,
                "notice_date": status.notice_date.isoformat() if status.notice_date else None,
            },
        )


def from_settings(settings: Settings, *, client: httpx.Client | None = None) -> RetractionsCheck:
    return RetractionsCheck(settings=settings.retractions, client=client)
