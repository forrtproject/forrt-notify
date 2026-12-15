from pathlib import Path

import httpx
import pytest
import respx

from forrt_notify.checks.flora_data import FloraCsvCache, FloraDataUnavailable, load_flora_csv
from forrt_notify.config import FloraSettings
from forrt_notify.doi import normalize_doi
from forrt_notify.http import build_client

FIXTURE = Path(__file__).parent.parent / "fixtures" / "flora" / "flora_filtered_slice.csv"
URL = "https://example.org/flora.csv"
HEADER = '"doi_o","doi_r","apa_ref_o","apa_ref_r","outcome","type"\n'
ROW = '"10.1000/abc","10.2000/rep","O1","R1","successful","replication"\n'
NOW = 1_000_000.0


def write_csv(tmp_path: Path, body: str, header: str = HEADER, bom: bool = True) -> Path:
    path = tmp_path / "flora.csv"
    path.write_text(("\ufeff" if bom else "") + header + body, encoding="utf-8")
    return path


def test_dedupes_rows(tmp_path):
    path = write_csv(
        tmp_path,
        '"10.1000/abc","10.2000/rep","O1","R1","successful","replication"\n'
        '"10.1000/abc","10.2000/rep","O1","R1","successful","replication"\n'
        '"10.1000/abc","","O1","","mixed","replication"\n',
    )
    pairs = load_flora_csv(path, replications_only=False)["10.1000/abc"]
    assert [p.doi_r for p in pairs] == ["10.2000/rep", None]


def test_every_outcome_is_kept(tmp_path):
    path = write_csv(
        tmp_path,
        '"10.1000/abc","10.2000/r1","O1","R1","cannot_be_determined","replication"\n'
        '"10.1000/abc","10.2000/r2","O1","R2","success","replication"\n'
        '"10.1000/abc","10.2000/r3","O1","R3","NA","replication"\n'
        '"10.1000/abc","10.2000/r4","O1","R4","technical failure, not checked","reproduction"\n',
    )
    pairs = load_flora_csv(path, replications_only=False)["10.1000/abc"]
    assert [(p.doi_r, p.outcome) for p in pairs] == [
        ("10.2000/r1", "cannot be determined"),
        ("10.2000/r2", "successful"),
        ("10.2000/r3", None),
        ("10.2000/r4", "technical failure, not checked"),
    ]


def test_reproduction_kept_without_filter(tmp_path):
    path = write_csv(tmp_path, '"10.1000/abc","10.2000/x","O","R","successful","reproduction"\n')
    assert load_flora_csv(path, replications_only=False)["10.1000/abc"][0].doi_r == "10.2000/x"


def test_replications_only_drops_reproductions_and_untyped_rows(tmp_path):
    path = write_csv(
        tmp_path,
        '"10.1000/abc","10.2000/repro","O","R","successful","reproduction"\n'
        '"10.1000/abc","10.2000/rep","O","R2","successful","replication"\n',
    )
    pairs = load_flora_csv(path, replications_only=True)["10.1000/abc"]
    assert [p.doi_r for p in pairs] == ["10.2000/rep"]

    untyped = tmp_path / "untyped.csv"
    untyped.write_text('"doi_o","doi_r","outcome"\n"10.1000/abc","10.2000/rep","successful"\n')
    assert load_flora_csv(untyped, replications_only=True) == {}
    assert "10.1000/abc" in load_flora_csv(untyped, replications_only=False)


def test_na_values_become_none_and_oa_url_must_be_http(tmp_path):
    header = '"doi_o","doi_r","outcome","oa_url_r","title_r"\n'
    path = write_csv(
        tmp_path,
        '"10.1000/abc","NA","failed","ftp://x","NA"\n'
        '"10.1000/abc","10.2000/r","failed","https://x.org/p","T"\n',
        header=header,
    )
    first, second = load_flora_csv(path, replications_only=False)["10.1000/abc"]
    assert (first.doi_r, first.oa_url_r, first.title_r) == (None, None, None)
    assert (second.oa_url_r, second.title_r) == ("https://x.org/p", "T")


def test_fixture_kidd_has_five_replications():
    pairs = load_flora_csv(FIXTURE, replications_only=False)["10.1126/science.1239918"]
    assert sorted(p.outcome for p in pairs) == ["failed", "failed", "mixed", "mixed", "successful"]
    assert any(p.oa_url_r is None for p in pairs)
    assert all(p.doi_r for p in pairs)


def test_fixture_replications_only_drops_just_the_reproductions():
    def kinds(*, replications_only: bool) -> set[str | None]:
        pairs = load_flora_csv(FIXTURE, replications_only=replications_only)
        return {pair.type for group in pairs.values() for pair in group}

    assert kinds(replications_only=True) == {"replication"}
    assert kinds(replications_only=False) == {"replication", "reproduction"}


def test_fixture_sici_doi_normalises_with_percent_escapes():
    pairs = load_flora_csv(FIXTURE, replications_only=False)
    expected = normalize_doi("10.1002/(sici)1099-0771(199806)11:2<107::aid-bdm292>3.0.co;2-y")
    assert expected is not None
    assert expected in pairs


@pytest.mark.parametrize("column", ["outcome_r", "replication_outcome"])
def test_outcome_fallback_columns(tmp_path, column):
    path = write_csv(
        tmp_path, '"10.1000/abc","10.2000/r","failure"\n', header=f'"doi_o","doi_r","{column}"\n'
    )
    assert load_flora_csv(path, replications_only=False)["10.1000/abc"][0].outcome == "failed"


def test_max_csv_mb_default():
    assert FloraSettings().max_csv_mb == 100


@respx.mock
def test_flora_cache_wrapper_requires_flora_columns(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(200, text="a,b\n1,2\n"))
    cache = FloraCsvCache(
        build_client(timeout=5), url=URL, path=tmp_path / "f.csv", ttl_hours=1, timeout_seconds=5
    )
    with pytest.raises(FloraDataUnavailable):
        cache.ensure_fresh()
    respx.get(URL).mock(return_value=httpx.Response(200, text=HEADER + ROW))
    assert cache.ensure_fresh().read_text() == HEADER + ROW
