from pathlib import Path

import httpx
import pytest
import respx

from forrt_notify.http import TransientHTTPError

BASE = "http://grobid.test"
URL = f"{BASE}/api/processReferences"
SHA = "ab" * 32
SHA2 = "cd" * 32
FIXTURE = Path(__file__).parent.parent / "fixtures" / "grobid" / "3eazu_v1.tei.xml"


def _client(timeout_seconds: float = 5):
    from forrt_notify.parsing.grobid import GrobidClient

    sleeps: list[float] = []
    http = httpx.Client()
    return GrobidClient(http, BASE, timeout_seconds=timeout_seconds, sleep=sleeps.append), sleeps


@respx.mock
def test_posts_pdf_and_returns_tei():
    tei = FIXTURE.read_text(encoding="utf-8")
    route = respx.post(URL).mock(return_value=httpx.Response(200, text=tei))
    client, _ = _client()

    assert client.process_references(b"%PDF-1.7 body") == tei

    request = route.calls.last.request
    body = request.content
    assert b'name="input"' in body
    assert b"%PDF-1.7 body" in body
    assert b'name="includeRawCitations"' in body
    assert b"\r\n\r\n1\r\n" in body
    assert "multipart/form-data" in request.headers["content-type"]


@respx.mock
def test_204_returns_none():
    respx.post(URL).mock(return_value=httpx.Response(204))
    client, _ = _client()
    assert client.process_references(b"%PDF") is None


@respx.mock
@pytest.mark.parametrize("status", [400, 500])
def test_rejection_is_not_retried(status):
    from forrt_notify.parsing.grobid import GrobidRejected

    route = respx.post(URL).mock(return_value=httpx.Response(status))
    client, sleeps = _client()
    with pytest.raises(GrobidRejected):
        client.process_references(b"%PDF")
    assert route.call_count == 1
    assert sleeps == []


@respx.mock
def test_503_is_retried_until_success():
    route = respx.post(URL).mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(503),
            httpx.Response(200, text="<TEI/>"),
        ]
    )
    client, sleeps = _client()
    assert client.process_references(b"%PDF") == "<TEI/>"
    assert route.call_count == 3
    assert len(sleeps) == 2


@respx.mock
def test_transport_errors_exhaust_to_transient_error():
    respx.post(URL).mock(side_effect=httpx.ConnectError("down"))
    client, _ = _client()
    with pytest.raises(TransientHTTPError):
        client.process_references(b"%PDF")


def test_cache_round_trip(tmp_path):
    from forrt_notify.parsing.grobid import TeiCache

    cache = TeiCache(tmp_path)
    assert cache.get(12, SHA) is None
    ref = cache.put(12, SHA, "<TEI>é</TEI>")
    assert ref == f"12/{SHA}.tei.xml"
    assert cache.get(12, SHA) == "<TEI>é</TEI>"
    assert cache.get(12, SHA2) is None
    assert cache.get(13, SHA) is None
    assert not list(tmp_path.rglob("*.tmp"))


def test_ref_for():
    from forrt_notify.parsing.grobid import TeiCache

    assert TeiCache(Path("/nowhere")).ref_for(12, SHA) == f"12/{SHA}.tei.xml"


def test_standalone_import():
    from forrt_notify.parsing import GrobidClient, GrobidRejected, TeiCache

    assert GrobidClient.__module__ == "forrt_notify.parsing.grobid"
    assert TeiCache.__module__ == "forrt_notify.parsing.grobid"
    assert issubclass(GrobidRejected, Exception)


@respx.mock
def test_tei_decoded_as_utf8_despite_charset_header():
    tei = "<TEI>Müller – naïve</TEI>"
    respx.post(URL).mock(
        return_value=httpx.Response(
            200,
            content=tei.encode("utf-8"),
            headers={"content-type": "application/xml; charset=ISO-8859-1"},
        )
    )
    client, _ = _client()
    assert client.process_references(b"%PDF") == tei


@respx.mock
def test_timeout_is_passed_per_request():
    route = respx.post(URL).mock(return_value=httpx.Response(200, text="<TEI/>"))
    client, _ = _client(timeout_seconds=7)
    client.process_references(b"%PDF")
    assert route.calls.last.request.extensions["timeout"]["read"] == 7


@respx.mock
def test_same_pdf_bytes_resent_on_retry():
    route = respx.post(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, text="<TEI/>")]
    )
    client, _ = _client()
    client.process_references(b"%PDF-unique-body")
    assert all(b"%PDF-unique-body" in call.request.content for call in route.calls)
    assert route.call_count == 2


@respx.mock
def test_503_exhaustion_raises_transient():
    respx.post(URL).mock(return_value=httpx.Response(503))
    client, sleeps = _client()
    with pytest.raises(TransientHTTPError):
        client.process_references(b"%PDF")
    assert len(sleeps) == 5


@pytest.mark.parametrize(
    ("document_id", "sha"),
    [
        (12, "../x"),
        (12, "../../" + "a" * 58),
        (12, "ab"),
        (12, "AB" * 32),
        ("../1", SHA),
        (True, SHA),
    ],
)
def test_cache_rejects_unsafe_keys(tmp_path, document_id, sha):
    from forrt_notify.parsing.grobid import TeiCache

    cache = TeiCache(tmp_path)
    with pytest.raises(ValueError):
        cache.get(document_id, sha)
    with pytest.raises(ValueError):
        cache.put(document_id, sha, "<TEI/>")
    assert not list(tmp_path.rglob("*"))


def test_jats_cache_round_trip_and_default_path(tmp_path):
    from forrt_notify.parsing.grobid import TeiCache

    cache = TeiCache(tmp_path)
    assert cache.ref_for(12, SHA) == f"12/{SHA}.tei.xml"
    assert cache.ref_for(12, SHA, fmt="jats") == f"12/{SHA}.jats.xml"
    assert cache.put(12, SHA, "<article/>", fmt="jats") == f"12/{SHA}.jats.xml"
    assert cache.get(12, SHA, fmt="jats") == "<article/>"
    assert cache.get(12, SHA) is None


def test_cache_rejects_unknown_format(tmp_path):
    from forrt_notify.parsing.grobid import TeiCache

    cache = TeiCache(tmp_path)
    for call in (
        lambda: cache.ref_for(12, SHA, fmt="pdf"),
        lambda: cache.get(12, SHA, fmt="../x"),
        lambda: cache.put(12, SHA, "x", fmt="docx"),
    ):
        with pytest.raises(ValueError):
            call()


def test_format_of_reads_ref_suffix():
    from forrt_notify.parsing.grobid import TeiCache

    assert TeiCache.format_of(f"12/{SHA}.tei.xml") == "tei"
    assert TeiCache.format_of(f"12/{SHA}.jats.xml") == "jats"
    with pytest.raises(ValueError):
        TeiCache.format_of(f"12/{SHA}.pdf")
