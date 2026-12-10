import json
from datetime import date
from pathlib import Path

import pytest

from forrt_notify.checks.csv_cache import CsvDataUnavailable
from forrt_notify.checks.retraction_data import (
    RetractionDataUnavailable,
    load_retraction_statuses,
)
from forrt_notify.doi import normalize_doi

FIXTURES = Path(__file__).parent.parent / "fixtures" / "retractions"
HEADER = '"RetractionDate","RetractionDOI","OriginalPaperDOI","RetractionNature"\n'


def run(tmp_path, *rows):
    path = tmp_path / "rw.csv"
    body = "".join(",".join(f'"{c}"' for c in r) + "\n" for r in rows)
    path.write_text(HEADER + body, encoding="utf-8")
    return load_retraction_statuses(path)


def test_matches_ore_output_minus_unavailable_notice():
    expected = json.loads((FIXTURES / "ore_expected.json").read_text())
    want = {}
    for key, nature in (("retractions", "Retraction"), ("concerns", "Expression of concern")):
        for original, notice in expected[key].items():
            if original == "10.9999/unavail.h":
                continue
            want[normalize_doi(original)] = (nature, normalize_doi(notice))
    got = load_retraction_statuses(FIXTURES / "retraction_watch_slice.csv")
    assert {k: (v.nature, v.notice_doi) for k, v in got.items()} == want


def test_unavailable_error_type():
    assert issubclass(RetractionDataUnavailable, CsvDataUnavailable)


@pytest.mark.parametrize(
    ("rows", "original", "nature", "notice"),
    [
        (
            [("1/5/2020 0:00", "10.1000/n", "10.1000/o", "Retraction")],
            "10.1000/o",
            "Retraction",
            "10.1000/n",
        ),
        (
            [("1/5/2020 0:00", "10.1000/n", "10.1000/o", "Expression of concern")],
            "10.1000/o",
            "Expression of concern",
            "10.1000/n",
        ),
        (
            [
                ("1/1/2019 0:00", "10.1000/n1", "10.1000/o", "Reinstatement"),
                ("6/1/2020 0:00", "10.1000/n2", "10.1000/o", "Retraction"),
            ],
            "10.1000/o",
            "Retraction",
            "10.1000/n2",
        ),
        (
            [
                ("1/1/2020 0:00", "10.1000/n1", "10.1000/o", "Expression of concern"),
                ("1/1/2020 0:00", "10.1000/n2", "10.1000/o", "Retraction"),
            ],
            "10.1000/o",
            "Retraction",
            "10.1000/n2",
        ),
        (
            [
                ("1/1/2020 0:00", "10.1000/n1", "10.1000/o", "Retraction"),
                ("1/1/2021 0:00", "10.1000/n2", "10.1000/o", "Expression of concern"),
            ],
            "10.1000/o",
            "Expression of concern",
            "10.1000/n2",
        ),
        (
            [
                ("1/1/2020 0:00", "10.1000/n", "10.1000/o", "Retraction"),
                ("1/1/2021 0:00", "unavailable", "10.1000/o", "Retraction"),
            ],
            "10.1000/o",
            "Retraction",
            "10.1000/n",
        ),
        (
            [("1/1/2020 0:00", "10.1000/N?utm=x", "HTTPS://DOI.ORG/10.1000/O?utm=x", "Retraction")],
            "10.1000/o",
            "Retraction",
            "10.1000/n",
        ),
    ],
    ids=[
        "retraction",
        "eoc",
        "retraction_after_reinstatement",
        "same_date_tie_retraction",
        "later_eoc_beats_retraction",
        "real_notice_preferred",
        "normalised",
    ],
)
def test_resolves(tmp_path, rows, original, nature, notice):
    status = run(tmp_path, *rows)[original]
    assert (status.nature, status.notice_doi) == (nature, notice)


@pytest.mark.parametrize(
    "rows",
    [
        [
            ("1/1/2019 0:00", "10.1000/n1", "10.1000/o", "Retraction"),
            ("6/1/2020 0:00", "10.1000/n2", "10.1000/o", "Reinstatement"),
        ],
        [("1/1/2020 0:00", "10.1000/n", "10.1000/o", "Correction")],
        [("1/1/2020 0:00", "10.1000/n", "10.1000/o", "")],
        [("1/1/2020 0:00", "unavailable", "10.1000/o", "Retraction")],
        [("1/1/2020 0:00", "", "10.1000/o", "Retraction")],
        [("1/1/2020 0:00", "10.1000/n", "unavailable", "Retraction")],
    ],
    ids=["reinstated", "correction", "blank", "unavailable_notice", "empty_notice", "bad_original"],
)
def test_absent(tmp_path, rows):
    assert run(tmp_path, *rows) == {}


def test_unparseable_date_sorts_first(tmp_path):
    got = run(
        tmp_path,
        ("garbage", "10.1000/n1", "10.1000/o", "Retraction"),
        ("1/1/2000 0:00", "10.1000/n2", "10.1000/o", "Expression of concern"),
    )
    assert got["10.1000/o"].nature == "Expression of concern"


def test_notice_date_parsed(tmp_path):
    got = run(tmp_path, ("8/1/2020 13:45", "10.1000/n", "10.1000/o", "Retraction"))
    assert got["10.1000/o"].notice_date == date(2020, 8, 1)


def test_notice_date_none_when_unparseable(tmp_path):
    got = run(tmp_path, ("garbage", "10.1000/n", "10.1000/o", "Retraction"))
    assert got["10.1000/o"].notice_date is None
