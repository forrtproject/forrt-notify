import os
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


def test_drops_non_protocol_outcomes(tmp_path):
    path = write_csv(
        tmp_path,
        '"10.1000/abc","10.2000/r1","O1","R1","descriptive only","replication"\n'
        '"10.1000/abc","10.2000/r2","O1","R2","success","replication"\n',
    )
    pairs = load_flora_csv(path, replications_only=False)["10.1000/abc"]
    assert [(p.doi_r, p.outcome) for p in pairs] == [("10.2000/r2", "successful")]


def test_reproduction_kept_without_filter_when_outcome_is_protocol(tmp_path):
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


def test_fixture_replications_only_matches_unfiltered():
    assert load_flora_csv(FIXTURE, replications_only=True) == load_flora_csv(
        FIXTURE, replications_only=False
    )


def test_fixture_sici_doi_normalises_with_percent_escapes():
    pairs = load_flora_csv(FIXTURE, replications_only=False)
    expected = normalize_doi("10.1002/(sici)1099-0771(199806)11:2<107::aid-bdm292>3.0.co;2-y")
    assert expected is not None
    assert expected in pairs


def make_cache(
    tmp_path: Path, path: Path | None = None, max_bytes: int = 1_000_000
) -> FloraCsvCache:
    return FloraCsvCache(
        build_client(timeout=5),
        url=URL,
        path=path or tmp_path / "data" / "flora.csv",
        ttl_hours=48,
        timeout_seconds=5,
        max_bytes=max_bytes,
        now=lambda: NOW,
    )


def age(path: Path, hours: float) -> None:
    os.utime(path, (NOW - hours * 3600, NOW - hours * 3600))


@respx.mock
def test_fresh_file_skips_download(tmp_path):
    path = tmp_path / "flora.csv"
    path.write_text("old")
    age(path, 1)
    route = respx.get(URL).mock(return_value=httpx.Response(200, text=HEADER + ROW))
    assert make_cache(tmp_path, path).ensure_fresh() == path
    assert not route.called
    assert path.read_text() == "old"


@respx.mock
def test_stale_file_is_refreshed(tmp_path):
    path = tmp_path / "flora.csv"
    path.write_text("old")
    age(path, 49)
    respx.get(URL).mock(return_value=httpx.Response(200, text=HEADER + ROW))
    make_cache(tmp_path, path).ensure_fresh()
    assert path.read_text() == HEADER + ROW
    assert list(path.parent.glob("*.tmp")) == []


@respx.mock
def test_missing_file_is_downloaded_creating_parent_dirs(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(200, text=HEADER + ROW))
    path = make_cache(tmp_path).ensure_fresh()
    assert path.read_text() == HEADER + ROW


@respx.mock
@pytest.mark.parametrize("failure", [httpx.Response(503), httpx.ConnectError("boom")])
def test_refresh_failure_keeps_stale_copy(tmp_path, failure):
    path = tmp_path / "flora.csv"
    path.write_text("old")
    age(path, 49)
    respx.get(URL).mock(side_effect=[failure])
    assert make_cache(tmp_path, path).ensure_fresh() == path
    assert path.read_text() == "old"


@respx.mock
def test_no_copy_and_failure_raises(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(404))
    with pytest.raises(FloraDataUnavailable):
        make_cache(tmp_path).ensure_fresh()


@respx.mock
def test_half_written_download_never_replaces_good_file(tmp_path):
    path = tmp_path / "flora.csv"
    path.write_text("good")
    age(path, 49)

    def broken_stream():
        yield b"partial"
        raise httpx.ReadError("cut off")

    respx.get(URL).mock(return_value=httpx.Response(200, content=broken_stream()))
    make_cache(tmp_path, path).ensure_fresh()
    assert path.read_text() == "good"
    assert list(path.parent.glob("*.tmp")) == []


@respx.mock
@pytest.mark.parametrize("body", ["", "<html><body>Not found</body></html>", HEADER])
def test_invalid_download_keeps_old_file(tmp_path, body):
    path = tmp_path / "flora.csv"
    path.write_text("good")
    age(path, 49)
    respx.get(URL).mock(return_value=httpx.Response(200, text=body))
    make_cache(tmp_path, path).ensure_fresh()
    assert path.read_text() == "good"


@respx.mock
def test_valid_download_with_bom_header_is_accepted(tmp_path):
    respx.get(URL).mock(
        return_value=httpx.Response(200, content=("\ufeff" + HEADER + ROW).encode())
    )
    assert make_cache(tmp_path).ensure_fresh().read_text(encoding="utf-8-sig") == HEADER + ROW


@pytest.mark.parametrize("column", ["outcome_r", "replication_outcome"])
def test_outcome_fallback_columns(tmp_path, column):
    path = write_csv(
        tmp_path, '"10.1000/abc","10.2000/r","failure"\n', header=f'"doi_o","doi_r","{column}"\n'
    )
    assert load_flora_csv(path, replications_only=False)["10.1000/abc"][0].outcome == "failed"


@respx.mock
def test_oversized_download_aborts_and_keeps_stale_copy(tmp_path):
    path = tmp_path / "flora.csv"
    path.write_text("good")
    age(path, 49)
    respx.get(URL).mock(return_value=httpx.Response(200, text=HEADER + ROW * 50))
    make_cache(tmp_path, path, max_bytes=200).ensure_fresh()
    assert path.read_text() == "good"
    assert list(tmp_path.glob("*.tmp")) == []


@respx.mock
def test_oversized_download_without_copy_raises(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(200, text=HEADER + ROW * 50))
    with pytest.raises(FloraDataUnavailable):
        make_cache(tmp_path, max_bytes=200).ensure_fresh()
    assert list((tmp_path / "data").glob("*")) == []


@respx.mock
def test_download_at_exact_limit_is_accepted(tmp_path):
    body = HEADER + ROW
    respx.get(URL).mock(return_value=httpx.Response(200, text=body))
    path = make_cache(tmp_path, max_bytes=len(body.encode())).ensure_fresh()
    assert path.read_text() == body


@respx.mock
def test_concurrent_temp_names_do_not_collide(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(200, text=HEADER + ROW))
    make_cache(tmp_path).ensure_fresh()
    (tmp_path / "data" / "flora.csv.tmp").write_text("someone else's download")
    make_cache(tmp_path, tmp_path / "data" / "flora.csv").ensure_fresh()
    assert (tmp_path / "data" / "flora.csv.tmp").read_text() == "someone else's download"


def test_max_csv_mb_default():
    assert FloraSettings().max_csv_mb == 100
