import mimetypes
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import httpx

from forrt_notify.config import IngestSettings, PsychArchivesSettings, Settings
from forrt_notify.doi import normalize_doi
from forrt_notify.http import TransientHTTPError, build_client, get_json, request_with_retry
from forrt_notify.logging import get_logger
from forrt_notify.models.schemas import RetiredStatus, SourceDocument, WorkType
from forrt_notify.parsing.raw_dois import extract_dois
from forrt_notify.parsing.xml_text import decode_xml

_OAI = "{http://www.openarchives.org/OAI/2.0/}"
_XOAI = "{http://www.lyncode.com/xoai}"
_OAI_ID_PREFIX = "oai:www.psycharchives.org:"
_HANDLE_RE = re.compile(r"\b(20\.500\.12034/\d+)(?:\.(\d+))?(?![\w/])")
_DOI_PREFIX = "10.23668/"
_SIDE_FILE_RE = re.compile(r"supplement|read.?me|tracked.changes|^SI[ _-]", re.IGNORECASE)
_NOTHING_FOUND = {"noRecordsMatch", "idDoesNotExist"}


class OaiError(Exception):
    pass


def parse_handle(text: str) -> tuple[str, str, int] | None:
    """Split a handle such as 20.500.12034/11899.3 into (handle, base handle, version)."""
    match = _HANDLE_RE.search(text)
    if match is None:
        return None
    return match.group(0), match.group(1), int(match.group(2) or 1)


def choose_main_file(files: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Pick the manuscript: not a supplement, PDF before other formats, then the largest."""
    originals = [f for f in files if f.get("bundleName") == "ORIGINAL"]
    main = [f for f in originals if not _SIDE_FILE_RE.search(f.get("name") or "")]
    return max(
        main or originals,
        key=lambda f: (f.get("mimeType") == "application/pdf", f.get("sizeBytes") or 0),
        default=None,
    )


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _dublin_core(metadata: ET.Element) -> dict[str, list[str]]:
    """Map dotted field names to values, without the language level."""
    values: dict[str, list[str]] = {}

    def walk(element: ET.Element, path: tuple[str, ...]) -> None:
        for child in element:
            name = child.get("name") or ""
            if child.tag == f"{_XOAI}element":
                walk(child, (*path, name))
            elif child.tag == f"{_XOAI}field" and name == "value" and child.text:
                values.setdefault(".".join(path[:-1]), []).append(child.text.strip())

    for schema in metadata.iterfind(f"{_XOAI}metadata/{_XOAI}element[@name='dc']"):
        walk(schema, ())
    return values


class PsychArchivesAdapter:
    name = "psycharchives"

    def __init__(
        self,
        client: httpx.Client,
        settings: PsychArchivesSettings,
        ingest: IngestSettings,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._settings = settings
        self._start = datetime.combine(ingest.start_date, datetime.min.time(), tzinfo=UTC)
        self._sleep = sleep
        self._requested = False
        self._log = get_logger(source=self.name)

    @classmethod
    @contextmanager
    def connect(cls, settings: Settings) -> Iterator["PsychArchivesAdapter"]:
        with build_client() as client:
            yield cls(client, settings.psycharchives, settings.ingest)

    def fetch_since(self, since: datetime, *, limit: int) -> list[SourceDocument]:
        records = sorted(self._list_records(since), key=self._datestamp)
        docs: list[SourceDocument] = []
        too_old = skipped = 0
        for record in records:
            if len(docs) >= limit:
                break
            try:
                doc = self._to_document(record)
                if doc.retired_as is None:
                    if doc.published_at < self._start:
                        too_old += 1
                        continue
                    doc = self._with_file(doc)
            except (KeyError, ValueError) as exc:
                skipped += 1
                self._log.warning(
                    "psycharchives_record_skipped",
                    source_id=record.findtext(f"{_OAI}header/{_OAI}identifier"),
                    error=repr(exc),
                )
                continue
            docs.append(doc)
        self._log.info(
            "psycharchives_fetch_done", fetched=len(docs), too_old=too_old, skipped=skipped
        )
        return docs

    def fetch_one(self, identifier: str) -> SourceDocument | None:
        handle = self._resolve_handle(identifier.strip())
        if handle is None:
            return None
        root = self._oai(
            verb="GetRecord", metadataPrefix="xoai", identifier=_OAI_ID_PREFIX + handle
        )
        record = root.find(f"{_OAI}GetRecord/{_OAI}record")
        if record is None:
            return None
        doc = self._to_document(record)
        return None if doc.retired_as is not None else self._with_file(doc, strict=True)

    def _pause(self) -> None:
        if self._requested:
            self._sleep(self._settings.request_delay_seconds)
        self._requested = True

    def _oai(self, **params: str) -> ET.Element:
        self._pause()
        url = f"{self._settings.base_url}/oai/request"
        response = request_with_retry(self._client, "GET", url, params=params, sleep=self._sleep)
        response.raise_for_status()
        root = ET.fromstring(decode_xml(response.content))
        error = root.find(f"{_OAI}error")
        if error is not None and error.get("code") not in _NOTHING_FOUND:
            raise OaiError(f"{error.get('code')}: {error.text}")
        return root

    def _list_records(self, since: datetime) -> Iterator[ET.Element]:
        params = {
            "metadataPrefix": "xoai",
            "set": self._settings.collection,
            "from": since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        while params:
            root = self._oai(verb="ListRecords", **params)
            yield from root.iterfind(f"{_OAI}ListRecords/{_OAI}record")
            token = root.findtext(f"{_OAI}ListRecords/{_OAI}resumptionToken")
            params = {"resumptionToken": token} if token else {}

    @staticmethod
    def _datestamp(record: ET.Element) -> str:
        return record.findtext(f"{_OAI}header/{_OAI}datestamp") or ""

    def _to_document(self, record: ET.Element) -> SourceDocument:
        modified_at = _utc(self._datestamp(record))
        parsed = parse_handle(record.findtext(f"{_OAI}header/{_OAI}identifier") or "")
        if parsed is None:
            raise ValueError("no PsychArchives handle")
        handle, base, version = parsed
        metadata = record.find(f"{_OAI}metadata")
        fields = {} if metadata is None else _dublin_core(metadata)
        deleted = metadata is None
        dois = [doi for doi in map(normalize_doi, fields.get("identifier.uri", [])) if doi]
        return SourceDocument(
            source=self.name,
            source_id=handle,
            work_family_id=base,
            version=version,
            work_type=WorkType.PREPRINT,
            provider=self.name,
            title="" if deleted else fields["title"][0],
            doi=dois[0] if dois else None,
            related_dois=extract_dois(" ".join(fields.get("relation.isversionof", []))),
            landing_url=f"{self._settings.base_url}/handle/{handle}",
            published_at=modified_at if deleted else _utc(fields["date.accessioned"][0]),
            retired_as=RetiredStatus.WITHDRAWN if deleted else None,
            metadata={"sync_cursor": modified_at.isoformat()},
        )

    def _with_file(self, doc: SourceDocument, *, strict: bool = False) -> SourceDocument:
        # The file links in the OAI records return 404, so they come from the REST API instead.
        self._pause()
        url = f"{self._settings.base_url}/rest/handle/{doc.source_id}"
        try:
            item = get_json(
                self._client, url, {"expand": "bitstreams"}, max_attempts=3, sleep=self._sleep
            )
        except (httpx.HTTPStatusError, TransientHTTPError) as exc:
            if strict:
                raise
            self._log.warning(
                "psycharchives_file_failed", source_id=doc.source_id, error_type=type(exc).__name__
            )
            return doc
        # Access-restricted papers list no files.
        file = choose_main_file(item.get("bitstreams") or [])
        if file is None:
            return doc
        mime = mimetypes.guess_type(file.get("name") or "")[0] or file.get("mimeType")
        file_url = f"{self._settings.base_url}/rest/bitstreams/{file['uuid']}/retrieve"
        return doc.model_copy(update={"file_url": file_url, "file_mime": mime})

    def _resolve_handle(self, identifier: str) -> str | None:
        parsed = parse_handle(identifier)
        if parsed is None:
            doi = normalize_doi(identifier)
            if doi is None or not doi.startswith(_DOI_PREFIX):
                return None
            response = request_with_retry(
                self._client,
                "GET",
                f"https://doi.org/{doi}",
                follow_redirects=False,
                sleep=self._sleep,
            )
            parsed = parse_handle(response.headers.get("Location", ""))
        return parsed[0] if parsed else None
