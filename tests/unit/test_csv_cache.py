import os
from pathlib import Path

import httpx
import pytest
import respx

from forrt_notify.checks.csv_cache import CsvCache, CsvDataUnavailable
from forrt_notify.http import build_client

URL = "https://example.org/flora.csv"
HEADER = '"doi_o","doi_r","apa_ref_o","apa_ref_r","outcome","type"\n'
ROW = '"10.1000/abc","10.2000/rep","O1","R1","successful","replication"\n'
NOW = 1_000_000.0


def make_cache(tmp_path: Path, path: Path | None = None, max_bytes: int = 1_000_000) -> CsvCache:
    return CsvCache(
        build_client(timeout=5),
        url=URL,
        path=path or tmp_path / "data" / "flora.csv",
        ttl_hours=48,
        timeout_seconds=5,
        max_bytes=max_bytes,
        required_columns=("doi_o", "doi_r"),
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
    with pytest.raises(CsvDataUnavailable):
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
    with pytest.raises(CsvDataUnavailable):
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
