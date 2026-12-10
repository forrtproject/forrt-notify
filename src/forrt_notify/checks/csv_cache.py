import csv
import os
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path

import httpx

from forrt_notify.logging import get_logger

log = get_logger(component="csv_cache")


class CsvDataUnavailable(Exception):
    pass


def field_name(name: str | None) -> str:
    return (name or "").replace("\ufeff", "").strip().strip('"').strip()


class CsvCache:
    def __init__(
        self,
        client: httpx.Client,
        *,
        url: str,
        path: Path,
        ttl_hours: float,
        timeout_seconds: float,
        max_bytes: int,
        required_columns: Sequence[str],
        now: Callable[[], float] = time.time,
        unavailable: type[CsvDataUnavailable] = CsvDataUnavailable,
        name: str = "csv",
    ) -> None:
        self._name = name
        self._client = client
        self._url = url
        self._path = path
        self._ttl_seconds = ttl_hours * 3600
        self._timeout = timeout_seconds
        self._max_bytes = max_bytes
        self._required = set(required_columns)
        self._now = now
        self._unavailable = unavailable

    def ensure_fresh(self) -> Path:
        if self._is_fresh():
            return self._path
        try:
            self._download()
        except Exception as exc:
            if not self._path.exists():
                raise self._unavailable(
                    f"cannot download {self._name} CSV to {self._path}"
                ) from exc
            log.warning(
                "csv_refresh_failed_using_stale",
                dataset=self._name,
                path=str(self._path),
                error=str(exc),
            )
        return self._path

    def _is_fresh(self) -> bool:
        try:
            mtime = self._path.stat().st_mtime
        except OSError:
            return False
        return self._now() - mtime < self._ttl_seconds

    def _validate(self, path: Path) -> None:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = csv.reader(handle)
            header = next(rows, [])
            has_data = next(rows, None) is not None
        if not self._required <= {field_name(name) for name in header}:
            raise ValueError("downloaded file is missing required CSV columns")
        if not has_data:
            raise ValueError("downloaded CSV has no data rows")

    def _download(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=self._path.parent, prefix=self._path.name + ".", suffix=".tmp", delete=False
            ) as handle:
                tmp = Path(handle.name)
                with self._client.stream("GET", self._url, timeout=self._timeout) as response:
                    response.raise_for_status()
                    received = 0
                    for chunk in response.iter_bytes():
                        received += len(chunk)
                        if received > self._max_bytes:
                            raise ValueError(f"CSV exceeds {self._max_bytes} bytes")
                        handle.write(chunk)
            self._validate(tmp)
            os.replace(tmp, self._path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
