import os
import re
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import httpx

from forrt_notify.http import request_with_retry


class GrobidRejected(Exception):
    pass


class GrobidClient:
    def __init__(
        self,
        client: httpx.Client,
        base_url: str,
        *,
        timeout_seconds: float,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._url = f"{base_url.rstrip('/')}/api/processReferences"
        self._timeout = timeout_seconds
        self._sleep = sleep

    def process_references(self, pdf: bytes) -> str | None:
        response = request_with_retry(
            self._client,
            "POST",
            self._url,
            retry_statuses={503},
            sleep=self._sleep,
            files={"input": ("file.pdf", pdf, "application/pdf")},
            data={"includeRawCitations": "1"},
            timeout=self._timeout,
        )
        if response.status_code == 200:
            return response.content.decode("utf-8")
        if response.status_code == 204:
            return None
        raise GrobidRejected(f"GROBID returned HTTP {response.status_code}")


_SHA256 = re.compile(r"[0-9a-f]{64}")
_CACHE_FORMATS = frozenset({"tei", "jats"})


class TeiCache:
    def __init__(self, root: Path) -> None:
        self._root = root

    def ref_for(self, document_id: int, file_sha256: str, fmt: str = "tei") -> str:
        if not isinstance(document_id, int) or isinstance(document_id, bool):
            raise ValueError(f"document_id must be an int, got {document_id!r}")
        if not isinstance(file_sha256, str) or not _SHA256.fullmatch(file_sha256):
            raise ValueError(f"file_sha256 must be 64 lowercase hex chars, got {file_sha256!r}")
        if fmt not in _CACHE_FORMATS:
            raise ValueError(f"fmt must be one of {sorted(_CACHE_FORMATS)}, got {fmt!r}")
        return f"{document_id}/{file_sha256}.{fmt}.xml"

    @staticmethod
    def format_of(tei_ref: str) -> str:
        for fmt in sorted(_CACHE_FORMATS):
            if tei_ref.endswith(f".{fmt}.xml"):
                return fmt
        raise ValueError(f"unrecognised cache ref: {tei_ref!r}")

    def get(self, document_id: int, file_sha256: str, fmt: str = "tei") -> str | None:
        path = self._root / self.ref_for(document_id, file_sha256, fmt)
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8")

    def put(self, document_id: int, file_sha256: str, tei: str, fmt: str = "tei") -> str:
        ref = self.ref_for(document_id, file_sha256, fmt)
        path = self._root / ref
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(tei, encoding="utf-8")
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
        return ref
