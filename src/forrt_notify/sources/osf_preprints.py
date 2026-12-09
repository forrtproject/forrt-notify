import mimetypes
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx

from forrt_notify.config import IngestSettings, OsfSettings
from forrt_notify.doi import normalize_doi
from forrt_notify.http import get_json
from forrt_notify.logging import get_logger
from forrt_notify.models.schemas import SourceDocument, WorkType
from forrt_notify.sources.osf_versions import base_id, parse_version, related_dois

_OSF_ID_RE = re.compile(r"^[a-z0-9]+(?:_v\d+)?$")
_OSF_DOI_RE = re.compile(r"^10\.\d+/osf\.io/([a-z0-9]+(?:_v\d+)?)$")
_METADATA_KEYS = ("date_created", "date_withdrawn", "is_latest_version", "is_published")


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class OsfPreprintsAdapter:
    name = "osf_preprints"

    def __init__(
        self,
        client: httpx.Client,
        osf: OsfSettings,
        ingest: IngestSettings,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._osf = osf
        self._ingest = ingest
        self._sleep = sleep
        self._log = get_logger(source=self.name)

    def _get(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return get_json(self._client, url, params, sleep=self._sleep)

    def fetch_since(self, since: datetime, *, limit: int) -> list[SourceDocument]:
        url: str | None = f"{self._osf.api_base}/preprints/"
        params: dict[str, Any] | None = {
            "filter[date_modified][gte]": since.isoformat(),
            "filter[date_published][gte]": self._ingest.start_date.isoformat(),
            "filter[is_published]": "true",
            "sort": "date_modified",
            "page[size]": self._osf.page_size,
        }
        docs: list[SourceDocument] = []
        excluded = 0
        while url and len(docs) < limit:
            page = self._get(url, params)
            for record in page.get("data", []):
                if len(docs) >= limit:
                    break
                provider = record.get("relationships", {}).get("provider", {}).get("data", {})
                if provider.get("id") in self._ingest.excluded_providers:
                    excluded += 1
                    continue
                doc = self._to_document(record)
                if doc is not None:
                    docs.append(doc)
            url = page.get("links", {}).get("next")
            params = None
            if url and len(docs) < limit:
                self._sleep(self._osf.request_delay_seconds)
        self._log.info("osf_fetch_done", fetched=len(docs), excluded_providers_skipped=excluded)
        return docs

    def fetch_one(self, identifier: str) -> SourceDocument | None:
        osf_id = self._resolve_id(identifier.strip())
        try:
            if osf_id is not None:
                record = self._get(f"{self._osf.api_base}/preprints/{osf_id}/")["data"]
            else:
                doi = normalize_doi(identifier)
                if doi is None:
                    return None
                found = self._get(f"{self._osf.api_base}/preprints/", {"filter[doi]": doi})
                if not found.get("data"):
                    return None
                record = found["data"][0]
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return None
            raise
        return self._to_document(record)

    @staticmethod
    def _resolve_id(identifier: str) -> str | None:
        if _OSF_ID_RE.match(identifier):
            return identifier
        parsed = urlparse(identifier)
        if parsed.hostname in ("osf.io", "www.osf.io"):
            segments = [s for s in parsed.path.split("/") if s]
            return segments[-1] if segments else None
        doi = normalize_doi(identifier)
        m = _OSF_DOI_RE.match(doi) if doi else None
        return m.group(1) if m else None

    def _to_document(self, record: dict[str, Any]) -> SourceDocument | None:
        osf_id: str = record["id"]
        attrs: dict[str, Any] = record.get("attributes", {})
        links: dict[str, Any] = record.get("links", {})
        published_at = _parse_datetime(attrs.get("date_published"))
        if published_at is None:
            self._log.warning("osf_record_skipped_bad_date", source_id=osf_id)
            return None
        modified_at = _parse_datetime(attrs.get("date_modified"))
        if modified_at is None:
            self._log.warning("osf_record_skipped_bad_date_modified", source_id=osf_id)
            return None
        file_url, file_mime = self._primary_file(record)
        return SourceDocument(
            source=self.name,
            source_id=osf_id,
            work_family_id=base_id(osf_id),
            version=parse_version(osf_id)[1],
            work_type=WorkType.PREPRINT,
            provider=record.get("relationships", {}).get("provider", {}).get("data", {}).get("id"),
            title=attrs.get("title", ""),
            doi=normalize_doi(links.get("preprint_doi")),
            related_dois=related_dois(links.get("preprint_doi"), attrs.get("doi")),
            landing_url=links.get("html", ""),
            file_url=file_url,
            file_mime=file_mime,
            published_at=published_at,
            metadata={
                **{k: attrs.get(k) for k in _METADATA_KEYS},
                "sync_cursor": modified_at.astimezone(UTC).isoformat(),
            },
        )

    def _primary_file(self, record: dict[str, Any]) -> tuple[str | None, str | None]:
        rel = record.get("relationships", {}).get("primary_file", {})
        href = rel.get("links", {}).get("related", {}).get("href")
        if not href:
            return None, None
        try:
            data = self._get(href)["data"]
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return None, None
            raise
        attrs = data.get("attributes", {})
        # Current OSF file responses often omit content_type.
        mime = attrs.get("content_type") or mimetypes.guess_type(attrs.get("name") or "")[0]
        return data.get("links", {}).get("download"), mime
