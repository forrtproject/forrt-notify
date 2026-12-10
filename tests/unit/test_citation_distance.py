from pathlib import Path

import httpx
import pytest
import respx

from forrt_notify.http import TransientHTTPError
from forrt_notify.parsing.cached import parse_cached_references
from forrt_notify.parsing.citation_distance import CitationFetcher, compute_citation_distance

FIXTURES = Path(__file__).parent.parent / "fixtures"
APA_MORSE = (FIXTURES / "enrich" / "crossref_apa_morse2020.txt").read_text(encoding="utf-8")
TEMPLATE = "https://cite.test/works/{doi}/transform"
DOI = "10.1177/1609406920909938"


def _raw_morse() -> str:
    text = (FIXTURES / "grobid" / "3eazu_v1.tei.xml").read_text(encoding="utf-8")
    refs = parse_cached_references(text, "tei")
    return next(r for r in refs if r.ref_index == 9).raw_citation


def test_distance_identical_after_compaction():
    assert (
        compute_citation_distance(
            "Morse, J. (2020). The changing face of qualitative inquiry. IJQM, 19. https://doi.org/10.1177/1609406920909938",
            "Morse, J. (2020). The changing face of qualitative inquiry. IJQM, 19.",
        )
        == 0.0
    )


def test_distance_strips_bare_and_prefixed_dois():
    assert compute_citation_distance("A (2020) x doi: 10.1000/abc", "A (2020) x 10.1000/zzz") == 0.0


def test_distance_folds_accents():
    assert compute_citation_distance("Café", "Cafe") == 0.0


def test_distance_both_empty_is_zero():
    assert compute_citation_distance("", "") == 0.0


def test_distance_disjoint_is_one():
    assert compute_citation_distance("aaaa", "bbbb") == 1.0


def test_distance_against_recorded_apa():
    assert compute_citation_distance(_raw_morse(), APA_MORSE) <= 0.05


def _fetcher(sleeps: list[float]) -> CitationFetcher:
    return CitationFetcher(
        httpx.Client(),
        url_template=TEMPLATE,
        style="apa",
        delay_seconds=0.2,
        sleep=sleeps.append,
    )


@respx.mock
def test_fetch_sends_style_and_returns_text():
    route = respx.get(f"https://cite.test/works/{DOI}/transform").mock(
        return_value=httpx.Response(200, content=APA_MORSE.encode("utf-8"))
    )
    sleeps: list[float] = []
    assert _fetcher(sleeps).fetch(DOI) == APA_MORSE.strip()
    assert route.calls[0].request.headers["Accept"] == "text/x-bibliography; style=apa"
    assert sleeps == [0.2]


@respx.mock
def test_fetch_404_returns_none():
    respx.get(f"https://cite.test/works/{DOI}/transform").mock(return_value=httpx.Response(404))
    assert _fetcher([]).fetch(DOI) is None


@respx.mock
def test_fetch_empty_body_returns_none():
    respx.get(f"https://cite.test/works/{DOI}/transform").mock(
        return_value=httpx.Response(200, content=b"  \n")
    )
    assert _fetcher([]).fetch(DOI) is None


@pytest.mark.parametrize("status", [400, 410])
@respx.mock
def test_fetch_other_4xx_returns_none(status):
    respx.get(f"https://cite.test/works/{DOI}/transform").mock(return_value=httpx.Response(status))
    assert _fetcher([]).fetch(DOI) is None


@respx.mock
def test_fetch_503_exhausts_retries():
    respx.get(f"https://cite.test/works/{DOI}/transform").mock(return_value=httpx.Response(503))
    with pytest.raises(TransientHTTPError):
        _fetcher([]).fetch(DOI)


@respx.mock
def test_fetch_percent_encodes_doi():
    route = respx.get(url__startswith="https://cite.test/works/").mock(
        return_value=httpx.Response(200, content=b"x")
    )
    _fetcher([]).fetch("10.1000/a#b?c")
    assert route.calls[0].request.url.raw_path == b"/works/10.1000/a%23b%3Fc/transform"
