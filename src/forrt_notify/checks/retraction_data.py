import csv
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from forrt_notify.checks.csv_cache import CsvDataUnavailable, field_name
from forrt_notify.doi import normalize_doi

RETRACTION = "Retraction"
EXPRESSION_OF_CONCERN = "Expression of concern"
REINSTATEMENT = "Reinstatement"

_NATURE_RANK = {RETRACTION: 3, REINSTATEMENT: 2, EXPRESSION_OF_CONCERN: 1}
_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d{2})")
_EARLIEST = datetime.min


class RetractionDataUnavailable(CsvDataUnavailable):
    pass


@dataclass(frozen=True)
class RetractionStatus:
    nature: str
    notice_doi: str
    notice_date: date | None


@dataclass(frozen=True)
class _Event:
    nature: str
    time: datetime
    notice: str | None


def _parse_date(text: str | None) -> datetime:
    match = _DATE.match((text or "").strip())
    if not match:
        return _EARLIEST
    month, day, year, hour, minute = (int(g) for g in match.groups())
    try:
        return datetime(year, month, day, hour, minute)
    except ValueError:
        return _EARLIEST


def _later(a: _Event, b: _Event) -> _Event:
    return b if (b.time, _NATURE_RANK[b.nature]) > (a.time, _NATURE_RANK[a.nature]) else a


def _resolve(events: list[_Event]) -> RetractionStatus | None:
    latest = events[0]
    for event in events[1:]:
        latest = _later(latest, event)
    if latest.nature == REINSTATEMENT:
        return None
    same = [e for e in events if e.nature == latest.nature]
    pool = [e for e in same if e.notice] or same
    pick = pool[0]
    for event in pool[1:]:
        if event.time > pick.time:
            pick = event
    if not pick.notice:
        return None
    notice_date = None if pick.time == _EARLIEST else pick.time.date()
    return RetractionStatus(latest.nature, pick.notice, notice_date)


def load_retraction_statuses(path: Path) -> dict[str, RetractionStatus]:
    by_doi: dict[str, list[_Event]] = {}
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            return {}
        columns = {field_name(name): name for name in reader.fieldnames}

        def value(row: dict[str, str | None], key: str) -> str | None:
            return row.get(columns.get(key, key))

        for row in reader:
            nature = (value(row, "RetractionNature") or "").strip()
            if nature not in _NATURE_RANK:
                continue
            original = normalize_doi(value(row, "OriginalPaperDOI"))
            if original is None:
                continue
            event = _Event(
                nature,
                _parse_date(value(row, "RetractionDate")),
                normalize_doi(value(row, "RetractionDOI")),
            )
            by_doi.setdefault(original, []).append(event)

    statuses: dict[str, RetractionStatus] = {}
    for original, events in by_doi.items():
        status = _resolve(events)
        if status is not None:
            statuses[original] = status
    return statuses
