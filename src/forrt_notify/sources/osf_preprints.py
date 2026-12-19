import mimetypes
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx

from forrt_notify.config import IngestSettings, OsfSettings, Settings
from forrt_notify.doi import normalize_doi
from forrt_notify.http import TransientHTTPError, build_client, get_json
from forrt_notify.logging import get_logger
from forrt_notify.models.schemas import RetiredStatus, SourceDocument, WorkType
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


def _retired_as(attrs: dict[str, Any]) -> RetiredStatus | None:
    if attrs.get("date_withdrawn"):
        return RetiredStatus.WITHDRAWN
    if attrs.get("is_latest_version") is False:
        return RetiredStatus.OLD_VERSION
    return None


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
        self._requested = False
        self._log = get_logger(source=self.name)

    @classmethod
    @contextmanager
    def connect(cls, settings: Settings) -> Iterator["OsfPreprintsAdapter"]:
        token = settings.osf.api_token.get_secret_value() if settings.osf.api_token else None
        with build_client(token=token) as client:
            yield cls(client, settings.osf, settings.ingest)

    def _get(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._requested:
            self._sleep(self._osf.request_delay_seconds)
        self._requested = True
        return get_json(self._client, url, params, sleep=self._sleep)

    @staticmethod
    def _provider_id(record: dict[str, Any]) -> str | None:
        provider = ((record.get("relationships") or {}).get("provider") or {}).get("data") or {}
        provider_id: str | None = provider.get("id")
        return provider_id

    def fetch_since(self, since: datetime, *, limit: int) -> list[SourceDocument]:
        url = f"{self._osf.api_base}/preprints/"

        def query(gte: str) -> dict[str, Any]:
            return {
                "filter[date_modified][gte]": gte,
                "filter[date_published][gte]": self._ingest.start_date.isoformat(),
                "filter[is_published]": "true",
                "sort": "date_modified",
                "page[size]": self._osf.page_size,
            }

        request_url: str = url
        params: dict[str, Any] | None = query(since.isoformat())
        docs: list[SourceDocument] = []
        seen: set[str] = set()
        excluded = skipped = 0
        while True:
            page = self._get(request_url, params)
            data: list[dict[str, Any]] = page.get("data") or []
            fresh = [r for r in data if r.get("id") not in seen]
            if not fresh:
                break
            for record in fresh:
                if len(docs) >= limit:
                    break
                seen.add(record["id"])
                if self._provider_id(record) in self._ingest.excluded_providers:
                    excluded += 1
                    continue
                try:
                    doc = self._to_document(record)
                except Exception as exc:
                    skipped += 1
                    self._log.warning(
                        "osf_record_skipped", source_id=record.get("id"), error=repr(exc)
                    )
                    continue
                if doc is not None:
                    docs.append(doc)
            next_link = (page.get("links") or {}).get("next")
            if len(docs) >= limit or not next_link:
                break
            modified = {(r.get("attributes") or {}).get("date_modified") for r in data}
            last = _parse_datetime((data[-1].get("attributes") or {}).get("date_modified"))
            if len(modified) == 1 or last is None:
                request_url, params = next_link, None
            else:
                request_url, params = url, query(last.isoformat())
        self._log.info(
            "osf_fetch_done",
            fetched=len(docs),
            excluded_providers_skipped=excluded,
            skipped=skipped,
        )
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
            # OSF answers 400, not 404, when asked for another server's DOI.
            if exc.response.status_code in (400, 404):
                return None
            raise
        return self._to_document(record, strict=True)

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

    def _to_document(
        self, record: dict[str, Any], *, strict: bool = False
    ) -> SourceDocument | None:
        osf_id: str = record["id"]
        attrs: dict[str, Any] = record.get("attributes") or {}
        links: dict[str, Any] = record.get("links") or {}
        published_at = _parse_datetime(attrs.get("date_published"))
        if published_at is None:
            self._log.warning("osf_record_skipped_bad_date", source_id=osf_id)
            return None
        modified_at = _parse_datetime(attrs.get("date_modified"))
        if modified_at is None:
            self._log.warning("osf_record_skipped_bad_date_modified", source_id=osf_id)
            return None
        retired_as = _retired_as(attrs)
        file_url = file_mime = None
        if strict or retired_as is None:
            file_url, file_mime = self._primary_file(record, strict=strict)
        return SourceDocument(
            source=self.name,
            source_id=osf_id,
            work_family_id=base_id(osf_id),
            version=parse_version(osf_id)[1],
            work_type=WorkType.PREPRINT,
            provider=self._provider_id(record),
            title=attrs.get("title") or "",
            doi=normalize_doi(links.get("preprint_doi")),
            related_dois=related_dois(links.get("preprint_doi"), attrs.get("doi")),
            landing_url=links.get("html") or "",
            file_url=file_url,
            file_mime=file_mime,
            published_at=published_at,
            retired_as=retired_as,
            metadata={
                **{k: attrs.get(k) for k in _METADATA_KEYS},
                "sync_cursor": modified_at.astimezone(UTC).isoformat(),
            },
        )

    def _primary_file(
        self, record: dict[str, Any], *, strict: bool = False
    ) -> tuple[str | None, str | None]:
        rel = (record.get("relationships") or {}).get("primary_file") or {}
        href = ((rel.get("links") or {}).get("related") or {}).get("href")
        if not href:
            return None, None
        osf_id = record.get("id")
        try:
            data = (self._get(href).get("data")) or {}
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if 400 <= status < 500 and status != 429:
                self._log.info("osf_primary_file_unavailable", source_id=osf_id, status=status)
                return None, None
            raise
        except TransientHTTPError as exc:
            if strict:
                raise
            self._log.warning("osf_primary_file_failed", source_id=osf_id, error=str(exc))
            return None, None
        attrs = data.get("attributes") or {}
        # Current OSF file responses often omit content_type.
        mime = attrs.get("content_type") or mimetypes.guess_type(attrs.get("name") or "")[0]
        return (data.get("links") or {}).get("download"), mime
