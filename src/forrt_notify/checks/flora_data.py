import csv
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from forrt_notify.checks.csv_cache import CsvCache, CsvDataUnavailable, field_name
from forrt_notify.doi import normalize_doi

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


class FloraDataUnavailable(CsvDataUnavailable):
    pass


def _clean(value: str | None) -> str | None:
    text = (value or "").strip()
    return None if text.lower() in _NA else text


def valid_url(value: str | None) -> str | None:
    text = _clean(value)
    return text if text and text.startswith(("http://", "https://")) else None


def map_outcome(value: str | None) -> str | None:
    text = _clean(value)
    return _OUTCOME_ALIASES.get(text.lower()) if text else None


def load_flora_csv(path: Path, *, replications_only: bool) -> dict[str, list[FloraPair]]:
    pairs: dict[str, list[FloraPair]] = {}
    seen: set[tuple[str | None, ...]] = set()
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            return pairs
        columns = {field_name(name): name for name in reader.fieldnames}

        def value(row: dict[str, str | None], key: str) -> str | None:
            return _clean(row.get(columns.get(key, key)))

        for row in reader:
            if replications_only and (value(row, "type") or "").lower() != "replication":
                continue
            doi_o = normalize_doi(value(row, "doi_o"))
            outcome = map_outcome(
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
                oa_url_r=valid_url(value(row, "oa_url_r")),
                type=value(row, "type"),
            )
            key = (pair.doi_o, pair.doi_r, pair.apa_ref_o, pair.apa_ref_r, pair.outcome)
            if key in seen:
                continue
            seen.add(key)
            pairs.setdefault(doi_o, []).append(pair)
    return pairs


class FloraCsvCache(CsvCache):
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
        super().__init__(
            client,
            url=url,
            path=path,
            ttl_hours=ttl_hours,
            timeout_seconds=timeout_seconds,
            max_bytes=max_bytes,
            required_columns=("doi_o", "doi_r"),
            now=now,
            unavailable=FloraDataUnavailable,
            name="flora",
        )
