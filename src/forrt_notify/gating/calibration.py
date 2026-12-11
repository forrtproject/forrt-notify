import csv
import math
from dataclasses import dataclass
from pathlib import Path

from forrt_notify.parsing.citation_distance import compute_citation_distance

_TRUE = {"yes", "true", "1", "y"}
_FALSE = {"no", "false", "0", "n"}
_CITATION_PAIRS = (
    ("raw_reference_grobid", "apa_reference"),
    ("raw_citation", "formatted_citation"),
)


@dataclass(frozen=True)
class LabelledMatch:
    distance: float
    correct: bool


@dataclass(frozen=True)
class BandReport:
    auto_pass: int
    auto_pass_wrong: int
    review: int
    rejected: int
    rejected_correct: int
    total: int


def _distance(row: dict[str, str | None]) -> float | None:
    raw = (row.get("match_distance") or "").strip()
    if raw:
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError(f"distance must be finite, got {raw!r}")
        return value
    for raw_col, formatted_col in _CITATION_PAIRS:
        if raw_col in row and formatted_col in row:
            raw_citation = (row[raw_col] or "").strip()
            formatted = (row[formatted_col] or "").strip()
            if not raw_citation or not formatted:
                return None
            return compute_citation_distance(raw_citation, formatted)
    return None


def load_labels(path: Path, *, label_column: str = "correct") -> list[LabelledMatch]:
    labels: list[LabelledMatch] = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or label_column not in reader.fieldnames:
            raise ValueError(f"label column {label_column!r} not found in {path}")
        fields = set(reader.fieldnames)
        if "match_distance" not in fields and not any(
            {raw, formatted} <= fields for raw, formatted in _CITATION_PAIRS
        ):
            raise ValueError(
                f"no distance columns in {path}: need match_distance, "
                "raw_reference_grobid+apa_reference, or raw_citation+formatted_citation"
            )
        for number, row in enumerate(reader, start=2):
            text = (row.get(label_column) or "").strip().lower()
            if not text:
                continue
            if text in _TRUE:
                correct = True
            elif text in _FALSE:
                correct = False
            else:
                raise ValueError(f"row {number}: unrecognised label {text!r}")
            try:
                distance = _distance(row)
            except ValueError as exc:
                raise ValueError(f"row {number}: bad distance ({exc})") from exc
            if distance is not None:
                labels.append(LabelledMatch(distance, correct))
    return labels


def evaluate(labels: list[LabelledMatch], *, auto_pass_max: float, review_max: float) -> BandReport:
    auto = [m for m in labels if m.distance <= auto_pass_max]
    rejected = [m for m in labels if m.distance > review_max]
    return BandReport(
        auto_pass=len(auto),
        auto_pass_wrong=sum(not m.correct for m in auto),
        review=len(labels) - len(auto) - len(rejected),
        rejected=len(rejected),
        rejected_correct=sum(m.correct for m in rejected),
        total=len(labels),
    )


def suggest(
    labels: list[LabelledMatch], *, max_wrong_rate: float = 0.0, max_lost_rate: float = 0.05
) -> tuple[float, float]:
    observed = sorted({m.distance for m in labels})
    auto_pass_max = 0.0
    for t in observed:
        within = [m for m in labels if m.distance <= t]
        if sum(not m.correct for m in within) / len(within) <= max_wrong_rate:
            auto_pass_max = t
    correct_total = sum(m.correct for m in labels)
    review_max = observed[-1] if observed else auto_pass_max
    for r in observed:
        if r < auto_pass_max:
            continue
        lost = sum(m.correct and m.distance > r for m in labels)
        if correct_total == 0 or lost / correct_total <= max_lost_rate:
            review_max = r
            break
    # Floor/ceil so rounding never moves a labelled item into a riskier band.
    floor_t = math.floor(round(auto_pass_max * 100, 6)) / 100
    ceil_r = math.ceil(round(max(review_max, auto_pass_max) * 100, 6)) / 100
    return floor_t, ceil_r
