import hashlib
import io
import os
import stat
import time
import zipfile
from pathlib import Path

import httpx
import pytest
import respx
from pdf_factory import make_pdf

from forrt_notify.config import ParsingSettings
from forrt_notify.http import TransientHTTPError
from forrt_notify.parsing import (
    DownloadSkipped,
    PreparedFile,
    Skip,
    convert_office_to_pdf,
    download_file,
    find_soffice,
    pdf_length_status,
    prepare_file,
    sniff_kind,
)
from forrt_notify.parsing.downloader import _office_extension

URL = "https://files.example.org/f"
OLE = bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 32


def make_zip(names: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in names.items():
            z.writestr(name, data)
    return buf.getvalue()


DOCX = make_zip({"word/document.xml": b"<x/>", "[Content_Types].xml": b"<x/>"})
ODT = make_zip({"mimetype": b"application/vnd.oasis.opendocument.text", "content.xml": b"<x/>"})


def sniff(tmp_path: Path, data: bytes):
    p = tmp_path / "f.bin"
    p.write_bytes(data)
    return sniff_kind(data[:16], p)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"%PDF-1.7 rest", "pdf"),
        (b"<!DOCTYPE html><html></html>", "convertible"),
        (DOCX, "convertible"),
        (ODT, "convertible"),
        (OLE, "convertible"),
        (make_zip({"a.txt": b"hi"}), None),
        (b"{\\rtf1\\ansi hello}", "convertible"),
        (b"\xef\xbb\xbf  \n<HTML><body/></HTML>", "convertible"),
        (b'<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"/>', "convertible"),
        (b'<html xmlns="http://www.w3.org/1999/xhtml"/>', "convertible"),
        (b'<?xml version="1.0"?><article xmlns:x="urn:x"><body/></article>', "jats"),
        (b'<svg xmlns="http://www.w3.org/2000/svg"/>', None),
        (b"<rss></rss>", None),
        (b"<article><unclosed", None),
        ("Café résumé naïve prose, with enough words to be text.\n".encode() * 3, "convertible"),
        (b"\x00\x01\x02random\x00bytes" * 10, None),
    ],
)
def test_sniff_kind(tmp_path, data, expected):
    assert sniff(tmp_path, data) == expected


@respx.mock
def test_download_file_returns_sha256(tmp_path):
    body = b"%PDF-1.4 hello"
    respx.get(URL).mock(return_value=httpx.Response(200, content=body))
    dest = tmp_path / "f"
    with httpx.Client() as c:
        assert download_file(c, URL, dest, max_bytes=1000) == hashlib.sha256(body).hexdigest()
    assert dest.read_bytes() == body


@respx.mock
def test_download_file_content_length_over_cap(tmp_path):
    respx.get(URL).mock(
        return_value=httpx.Response(200, content=b"x", headers={"Content-Length": "999999999"})
    )
    dest = tmp_path / "f"
    with httpx.Client() as c, pytest.raises(DownloadSkipped) as e:
        download_file(c, URL, dest, max_bytes=1000)
    assert e.value.reason == "too_large"
    assert not dest.exists()


@respx.mock
def test_download_file_stream_over_cap(tmp_path):
    def chunks():
        for _ in range(5):
            yield b"x" * 400

    respx.get(URL).mock(return_value=httpx.Response(200, content=chunks()))
    dest = tmp_path / "f"
    with httpx.Client() as c, pytest.raises(DownloadSkipped) as e:
        download_file(c, URL, dest, max_bytes=1000)
    assert e.value.reason == "too_large"
    assert not dest.exists()


@respx.mock
def test_download_file_gone(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(410))
    with httpx.Client() as c, pytest.raises(DownloadSkipped) as e:
        download_file(c, URL, tmp_path / "f", max_bytes=1000)
    assert e.value.reason == "file_gone"


@respx.mock
def test_download_file_retries_503(tmp_path):
    respx.get(URL).mock(side_effect=[httpx.Response(503), httpx.Response(200, content=b"ok")])
    sleeps: list[float] = []
    with httpx.Client() as c:
        download_file(c, URL, tmp_path / "f", max_bytes=1000, sleep=sleeps.append)
    assert len(sleeps) == 1
    assert (tmp_path / "f").read_bytes() == b"ok"


@respx.mock
def test_download_file_exhausted_retries(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(503))
    with httpx.Client() as c, pytest.raises(TransientHTTPError):
        download_file(c, URL, tmp_path / "f", max_bytes=1000, sleep=lambda s: None)
    assert not (tmp_path / "f").exists()


@respx.mock
@pytest.mark.parametrize("status", [400, 401, 403, 451])
def test_download_file_other_4xx_is_file_unavailable(tmp_path, status):
    respx.get(URL).mock(return_value=httpx.Response(status))
    with httpx.Client() as c, pytest.raises(DownloadSkipped) as exc:
        download_file(c, URL, tmp_path / "f", max_bytes=1000)
    assert exc.value.reason == "file_unavailable"


def test_pdf_length_status(tmp_path):
    cases = [
        (make_pdf(pages=6, words_per_page=200), "ok"),
        (make_pdf(pages=2, words_per_page=600), "too_short"),
        (make_pdf(pages=6, words_per_page=10), "too_short"),
        (b"%PDF-1.4 garbage", "unreadable"),
    ]
    for i, (data, expected) in enumerate(cases):
        p = tmp_path / f"{i}.pdf"
        p.write_bytes(data)
        assert pdf_length_status(p, min_pages=5, min_words=1000) == expected


def stub(tmp_path: Path, body: str) -> str:
    p = tmp_path / "stub.sh"
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


def test_convert_office_to_pdf_success(tmp_path):
    src = tmp_path / "in" / "file.docx"
    src.parent.mkdir()
    src.write_bytes(DOCX)
    out = tmp_path / "out"
    out.mkdir()
    script = stub(
        tmp_path,
        'while [ "$1" != "--outdir" ]; do shift; done\n'
        'outdir="$2"\nfor last; do :; done\n'
        'b=$(basename "$last")\necho pdf > "$outdir/${b%.*}.pdf"\n',
    )
    result = convert_office_to_pdf(src, out, soffice_bin=script, timeout_seconds=10)
    assert result == out / "file.pdf"
    assert result.exists()


def test_convert_office_to_pdf_nonzero_exit(tmp_path):
    src = tmp_path / "file.docx"
    src.write_bytes(DOCX)
    script = stub(tmp_path, "exit 1\n")
    assert convert_office_to_pdf(src, tmp_path, soffice_bin=script, timeout_seconds=10) is None


def test_convert_office_to_pdf_timeout_kills_group(tmp_path):
    src = tmp_path / "file.docx"
    src.write_bytes(DOCX)
    pidfile = tmp_path / "pid"
    script = stub(tmp_path, f"sleep 30 &\necho $! > {pidfile}\nwait\n")
    assert convert_office_to_pdf(src, tmp_path, soffice_bin=script, timeout_seconds=0.5) is None
    child = int(pidfile.read_text())
    for _ in range(20):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("child process survived")


def test_convert_office_to_pdf_missing_binary(tmp_path):
    src = tmp_path / "file.docx"
    src.write_bytes(DOCX)
    assert (
        convert_office_to_pdf(src, tmp_path, soffice_bin="/nonexistent/soffice", timeout_seconds=1)
        is None
    )


def test_find_soffice_configured_wins():
    assert find_soffice("/opt/x/soffice") == "/opt/x/soffice"


def test_find_soffice_falls_back_to_path(monkeypatch):
    monkeypatch.setattr(
        "forrt_notify.parsing.downloader.shutil.which",
        lambda name: "/bin/libreoffice" if name == "libreoffice" else None,
    )
    assert find_soffice("") == "/bin/libreoffice"


def test_find_soffice_falls_back_to_macos_app(monkeypatch, tmp_path):
    app = tmp_path / "soffice"
    app.touch()
    monkeypatch.setattr("forrt_notify.parsing.downloader.shutil.which", lambda name: None)
    monkeypatch.setattr("forrt_notify.parsing.downloader.MACOS_SOFFICE", app)
    assert find_soffice("") == str(app)


def test_find_soffice_none_when_missing(monkeypatch, tmp_path):
    monkeypatch.setattr("forrt_notify.parsing.downloader.shutil.which", lambda name: None)
    monkeypatch.setattr("forrt_notify.parsing.downloader.MACOS_SOFFICE", tmp_path / "missing")
    assert find_soffice("") is None


@respx.mock
def test_prepare_file_html_needs_conversion(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(200, content=b"<!DOCTYPE html><html>"))
    with httpx.Client() as c:
        r = prepare_file(c, URL, tmp_path, ParsingSettings(), soffice_bin=None)
    assert r == Skip("conversion_unavailable")


@respx.mock
def test_prepare_file_office_without_soffice(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(200, content=DOCX))
    with httpx.Client() as c:
        r = prepare_file(c, URL, tmp_path, ParsingSettings(), soffice_bin=None)
    assert r == Skip("conversion_unavailable")


@respx.mock
def test_prepare_file_office_conversion_failed(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(200, content=DOCX))
    script = stub(tmp_path, "exit 1\n")
    with httpx.Client() as c:
        r = prepare_file(c, URL, tmp_path / "w", ParsingSettings(), soffice_bin=script)
    assert r == Skip("conversion_failed")


@respx.mock
def test_prepare_file_calls_on_convert_before_converting_office_files(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(200, content=DOCX))
    script = stub(tmp_path, "exit 1\n")
    calls: list[str] = []
    with httpx.Client() as c:
        prepare_file(
            c,
            URL,
            tmp_path / "w",
            ParsingSettings(),
            soffice_bin=script,
            on_convert=lambda: calls.append("convert"),
        )
    assert calls == ["convert"]


@respx.mock
def test_prepare_file_does_not_call_on_convert_for_xml(tmp_path):
    respx.get(URL).mock(
        return_value=httpx.Response(200, content=b"<?xml version='1.0'?><article/>")
    )
    calls: list[str] = []
    with httpx.Client() as c:
        prepare_file(
            c,
            URL,
            tmp_path / "w",
            ParsingSettings(),
            soffice_bin=None,
            on_convert=lambda: calls.append("x"),
        )
    assert calls == []


@respx.mock
def test_prepare_file_office_converted(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(200, content=DOCX))
    pdf = tmp_path / "real.pdf"
    pdf.write_bytes(make_pdf(pages=6, words_per_page=200))
    script = stub(
        tmp_path,
        'while [ "$1" != "--outdir" ]; do shift; done\noutdir="$2"\n'
        f'for last; do :; done\nb=$(basename "$last")\ncp {pdf} "$outdir/${{b%.*}}.pdf"\n',
    )
    with httpx.Client() as c:
        r = prepare_file(c, URL, tmp_path / "w", ParsingSettings(), soffice_bin=script)
    assert isinstance(r, PreparedFile)
    assert r.converted_from == "convertible"
    assert r.file_sha256 == hashlib.sha256(DOCX).hexdigest()


@respx.mock
def test_prepare_file_too_short(tmp_path):
    respx.get(URL).mock(
        return_value=httpx.Response(200, content=make_pdf(pages=2, words_per_page=50))
    )
    with httpx.Client() as c:
        r = prepare_file(c, URL, tmp_path, ParsingSettings(), soffice_bin=None)
    assert r == Skip("too_short")


@respx.mock
def test_prepare_file_file_gone_and_too_large(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(404))
    with httpx.Client() as c:
        assert prepare_file(c, URL, tmp_path, ParsingSettings(), soffice_bin=None) == Skip(
            "file_gone"
        )
    respx.get(URL).mock(
        return_value=httpx.Response(200, content=b"x", headers={"Content-Length": str(10**9)})
    )
    with httpx.Client() as c:
        assert prepare_file(c, URL, tmp_path, ParsingSettings(), soffice_bin=None) == Skip(
            "too_large"
        )


@respx.mock
def test_prepare_file_good_pdf(tmp_path):
    data = make_pdf(pages=6, words_per_page=200)
    respx.get(URL).mock(return_value=httpx.Response(200, content=data))
    with httpx.Client() as c:
        r = prepare_file(c, URL, tmp_path, ParsingSettings(), soffice_bin=None)
    assert isinstance(r, PreparedFile)
    assert r.converted_from == "pdf"
    assert r.file_sha256 == hashlib.sha256(data).hexdigest()
    assert r.path.exists()


def deflated_zip(names: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in names.items():
            z.writestr(name, data)
    return buf.getvalue()


@respx.mock
def test_prepare_file_corrupt_zip_entry_is_unsupported(tmp_path):
    data = bytearray(deflated_zip({"mimetype": b"application/vnd.oasis.opendocument.text" * 50}))
    start = data.index(b"mimetype") + len("mimetype")
    for i in range(start + 2, start + 12):
        data[i] ^= 0xFF
    respx.get(URL).mock(return_value=httpx.Response(200, content=bytes(data)))
    with httpx.Client() as c:
        r = prepare_file(c, URL, tmp_path, ParsingSettings(), soffice_bin="/bin/true")
    assert r == Skip("unsupported_format")


@respx.mock
def test_download_file_deadline_is_transient(tmp_path):
    ticks = iter(range(0, 1000, 10))
    respx.get(URL).mock(return_value=httpx.Response(200, content=b"x" * 200_000))
    sleeps: list[float] = []
    dest = tmp_path / "f"
    with httpx.Client() as c, pytest.raises(TransientHTTPError):
        download_file(
            c,
            URL,
            dest,
            max_bytes=10**7,
            max_seconds=5,
            sleep=sleeps.append,
            clock=lambda: next(ticks),
        )
    assert len(sleeps) == 5
    assert not dest.exists()


@respx.mock
def test_download_file_deadline_checked_per_received_piece(tmp_path):
    yielded = 0

    def drip():
        nonlocal yielded
        for _ in range(1000):
            yielded += 1
            yield b"x" * 100

    ticks = {"n": 0}

    def ticking_clock():
        ticks["n"] += 1
        return float(ticks["n"])

    respx.get(URL).mock(side_effect=lambda request: httpx.Response(200, content=drip()))
    with httpx.Client() as c, pytest.raises(TransientHTTPError):
        download_file(
            c,
            URL,
            tmp_path / "f",
            max_bytes=10**7,
            max_seconds=3,
            sleep=lambda s: None,
            clock=ticking_clock,
        )
    assert yielded < 100
    assert not (tmp_path / "f").exists()


JATS_FIXTURE = (
    Path(__file__).parent.parent / "fixtures" / "jats" / "element_citation_PMC4573467.xml"
)
TEI_FIXTURE = Path(__file__).parent.parent / "fixtures" / "grobid" / "3eazu_v1.tei.xml"


def test_sniff_jats_fixture_with_doctype(tmp_path):
    assert sniff(tmp_path, JATS_FIXTURE.read_bytes()) == "jats"


def test_sniff_tei_fixture(tmp_path):
    assert sniff(tmp_path, TEI_FIXTURE.read_bytes()) == "tei"


@pytest.mark.parametrize(
    ("ns", "expected"),
    [
        ("http://jats.nlm.nih.gov", "jats"),
        ("https://jats.nlm.nih.gov", "jats"),
        ("http://jats.nlm.nih.gov/ns/archiving/1.4/", "jats"),
        ("https://jats.nlm.nih.gov/ns/archiving/1.4/", "jats"),
        ("http://example.org", None),
        ("urn:x", None),
    ],
)
def test_sniff_article_namespace(tmp_path, ns, expected):
    assert sniff(tmp_path, f'<article xmlns="{ns}"/>'.encode()) == expected


@pytest.mark.parametrize(
    "data",
    [
        b'<?xml version="1.0" encoding="bogus"?><article/>',
        b'<?xml version="1.0" encoding="utf-16"?><article/>',
        b"<",
        b"<?xml",
    ],
)
def test_sniff_never_raises_on_odd_xml(tmp_path, data):
    assert sniff(tmp_path, data) in (None, "jats", "convertible")


def test_sniff_text_with_multibyte_cut_at_8kib(tmp_path):
    data = b"a" * 8191 + "é".encode()
    assert sniff(tmp_path, data) == "convertible"


def test_sniff_xml_reads_only_root_start(tmp_path):
    data = b"<article>" + b"<p>x</p>" * 100_000 + b"</article"
    assert sniff(tmp_path, data) == "jats"


@respx.mock
def test_prepare_file_jats_skips_conversion_and_length_check(tmp_path):
    body = JATS_FIXTURE.read_bytes()
    respx.get(URL).mock(return_value=httpx.Response(200, content=body))
    with httpx.Client() as c:
        r = prepare_file(c, URL, tmp_path, ParsingSettings(), soffice_bin="/nonexistent/soffice")
    assert isinstance(r, PreparedFile)
    assert r.kind == "jats"
    assert r.converted_from == "jats"
    assert r.file_sha256 == hashlib.sha256(body).hexdigest()
    assert r.path.read_bytes() == body


@respx.mock
def test_prepare_file_tei(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(200, content=TEI_FIXTURE.read_bytes()))
    with httpx.Client() as c:
        r = prepare_file(c, URL, tmp_path, ParsingSettings(), soffice_bin=None)
    assert isinstance(r, PreparedFile)
    assert r.kind == "tei"


@respx.mock
def test_prepare_file_rtf_without_soffice(tmp_path):
    respx.get(URL).mock(return_value=httpx.Response(200, content=b"{\\rtf1 hello}"))
    with httpx.Client() as c:
        r = prepare_file(c, URL, tmp_path, ParsingSettings(), soffice_bin=None)
    assert r == Skip("conversion_unavailable")


@respx.mock
def test_prepare_file_svg_unsupported(tmp_path):
    respx.get(URL).mock(
        return_value=httpx.Response(200, content=b'<svg xmlns="http://www.w3.org/2000/svg"/>')
    )
    with httpx.Client() as c:
        r = prepare_file(c, URL, tmp_path, ParsingSettings(), soffice_bin=None)
    assert r == Skip("unsupported_format")


@pytest.mark.parametrize(
    ("data", "ext"),
    [
        (OLE, ".doc"),
        (DOCX, ".docx"),
        (ODT, ".odt"),
        (b"{\\rtf1 x}", ".rtf"),
        (b"<html><body>hi</body></html>", ".html"),
        (b"plain words here", ".txt"),
    ],
)
def test_office_extension_mapping(tmp_path, data, ext):
    p = tmp_path / "download.bin"
    p.write_bytes(data)
    assert _office_extension(p) == ext
