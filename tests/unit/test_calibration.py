import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from forrt_notify.cli import app
from forrt_notify.gating.calibration import LabelledMatch, evaluate, load_labels, suggest


def _labels(*pairs: tuple[float, bool]) -> list[LabelledMatch]:
    return [LabelledMatch(d, ok) for d, ok in pairs]


def test_load_labels_reads_bom_and_label_variants(tmp_path: Path):
    path = tmp_path / "labels.csv"
    path.write_text(
        "match_distance,correct\n0.1,Yes\n0.2, false \n0.3,1\n0.4,\n", encoding="utf-8-sig"
    )
    labels = load_labels(path)
    assert labels == _labels((0.1, True), (0.2, False), (0.3, True))


def test_load_labels_computes_distance_from_v1_columns(tmp_path: Path):
    path = tmp_path / "labels.csv"
    path.write_text(
        "raw_reference_grobid,apa_reference,correct\nSmith 2020 A title,Smith 2020 A title,yes\n"
    )
    assert load_labels(path) == _labels((0.0, True))


def test_load_labels_rejects_unknown_label(tmp_path: Path):
    path = tmp_path / "labels.csv"
    path.write_text("match_distance,correct\n0.1,yes\n0.2,maybe\n")
    with pytest.raises(ValueError, match="row 3"):
        load_labels(path)


def test_evaluate_counts_both_sides_of_the_cutoff():
    report = evaluate(
        _labels((0.1, True), (0.2, False), (0.3, True), (0.5, False)), auto_pass_max=0.22
    )
    assert (report.auto_pass, report.auto_pass_wrong) == (2, 1)
    assert (report.rejected, report.rejected_correct) == (2, 1)
    assert report.total == 4


def test_suggest_picks_the_highest_safe_cutoff():
    labels = _labels(
        (0.05, True), (0.1, True), (0.15, False), (0.3, True), (0.4, True), (0.6, False)
    )
    assert suggest(labels) == 0.1
    assert suggest(labels, max_wrong_rate=0.25) == 0.4


def test_calibrate_cli_reports_json(tmp_path: Path):
    path = tmp_path / "labels.csv"
    path.write_text("match_distance,correct\n0.1,yes\n0.3,yes\n0.9,no\n")
    result = CliRunner().invoke(app, ["calibrate", str(path)])
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert data["rows"] == 3
    assert data["current"]["total"] == 3
    assert set(data["suggested"]) == {"auto_pass_max", "report"}


def test_calibrate_cli_no_labels_exits_1(tmp_path: Path):
    path = tmp_path / "labels.csv"
    path.write_text("match_distance,correct\n0.1,\n")
    result = CliRunner().invoke(app, ["calibrate", str(path)])
    assert result.exit_code == 1
    assert "No labelled rows" in result.output


def test_suggest_rounds_towards_the_safe_side() -> None:
    labels = [
        LabelledMatch(0.146, True),
        LabelledMatch(0.148, False),
    ]
    assert suggest(labels) == 0.14


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf"])
def test_load_labels_rejects_non_finite_distance(tmp_path: Path, bad: str) -> None:
    path = tmp_path / "labels.csv"
    path.write_text(f"match_distance,correct\n0.1,yes\n{bad},no\n")
    with pytest.raises(ValueError, match="row 3"):
        load_labels(path)


def test_load_labels_rejects_csv_without_distance_columns(tmp_path: Path) -> None:
    path = tmp_path / "labels.csv"
    path.write_text("distance,correct\n0.1,yes\n")
    with pytest.raises(ValueError, match="no distance columns in"):
        load_labels(path)
