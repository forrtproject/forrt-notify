import csv
import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from forrt_notify.doi import normalize_doi
from forrt_notify.logging import get_logger

log = get_logger(component="flora_data")

_OUTCOME_ALIASES = {
    "success": "successful",
    "successful": "successful",
    "failure": "failed",
    "failed": "failed",
    "mixed": "mixed",
}
_NA = {"", "na"}


@dataclass(frozen=True)
class FloraPair:
    doi_o: str
    doi_r: str | None
    apa_ref_o: str | None
    apa_ref_r: str | None
    title_r: str | None
    outcome: str
    oa_url_r: str | None
    type: str | None = None


class FloraDataUnavailable(Exception):
    pass


def _clean(value: str | None) -> str | None:
    text = (value or "").strip()
    return None if text.lower() in _NA else text


def _field_name(name: str | None) -> str:
    return (name or "").replace("\ufeff", "").strip().strip('"').strip()


def _valid_url(value: str | None) -> str | None:
    text = _clean(value)
    return text if text and text.startswith(("http://", "https://")) else None


def _outcome(value: str | None) -> str | None:
    text = _clean(value)
    return _OUTCOME_ALIASES.get(text.lower()) if text else None


def load_flora_csv(path: Path, *, replications_only: bool) -> dict[str, list[FloraPair]]:
    pairs: dict[str, list[FloraPair]] = {}
    seen: set[tuple[str | None, ...]] = set()
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            return pairs
        columns = {_field_name(name): name for name in reader.fieldnames}

        def value(row: dict[str, str | None], key: str) -> str | None:
            return _clean(row.get(columns.get(key, key)))

        for row in reader:
            if replications_only and (value(row, "type") or "").lower() != "replication":
                continue
            doi_o = normalize_doi(value(row, "doi_o"))
            outcome = _outcome(
                value(row, "outcome")
                or value(row, "outcome_r")
                or value(row, "replication_outcome")
            )
            if doi_o is None or outcome is None:
                continue
            pair = FloraPair(
                doi_o=doi_o,
                doi_r=normalize_doi(value(row, "doi_r")),
                apa_ref_o=value(row, "apa_ref_o"),
                apa_ref_r=value(row, "apa_ref_r"),
                title_r=value(row, "title_r"),
                outcome=outcome,
                oa_url_r=_valid_url(value(row, "oa_url_r")),
                type=value(row, "type"),
            )
            key = (pair.doi_o, pair.doi_r, pair.apa_ref_o, pair.apa_ref_r, pair.outcome)
            if key in seen:
                continue
            seen.add(key)
            pairs.setdefault(doi_o, []).append(pair)
    return pairs


def _validate_download(path: Path) -> None:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = csv.reader(handle)
        header = next(rows, [])
        has_data = next(rows, None) is not None
    names = {_field_name(name) for name in header}
    if not {"doi_o", "doi_r"} <= names:
        raise ValueError("downloaded file is not a FLoRA CSV")
    if not has_data:
        raise ValueError("downloaded FLoRA CSV has no data rows")


class FloraCsvCache:
    def __init__(
        self,
        client: httpx.Client,
        *,
        url: str,
        path: Path,
        ttl_hours: float,
        timeout_seconds: float,
        max_bytes: int = 100 * 1024 * 1024,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._client = client
        self._url = url
        self._path = path
        self._ttl_seconds = ttl_hours * 3600
        self._timeout = timeout_seconds
        self._max_bytes = max_bytes
        self._now = now

    def ensure_fresh(self) -> Path:
        if self._is_fresh():
            return self._path
        try:
            self._download()
        except Exception as exc:
            if not self._path.exists():
                raise FloraDataUnavailable(f"cannot download FLoRA CSV to {self._path}") from exc
            log.warning(
                "flora_csv_refresh_failed_using_stale", path=str(self._path), error=str(exc)
            )
        return self._path

    def _is_fresh(self) -> bool:
        try:
            mtime = self._path.stat().st_mtime
        except OSError:
            return False
        return self._now() - mtime < self._ttl_seconds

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
                            raise ValueError(f"FLoRA CSV exceeds {self._max_bytes} bytes")
                        handle.write(chunk)
            _validate_download(tmp)
            os.replace(tmp, self._path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
