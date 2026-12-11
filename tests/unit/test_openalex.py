import json
from pathlib import Path

import httpx
import pytest
import respx

from forrt_notify.http import TransientHTTPError
from forrt_notify.parsing.matching import LookupFailed, ReferenceQuery
from forrt_notify.parsing.openalex import OpenAlexLookup

FIXTURES = Path(__file__).parent.parent / "fixtures" / "enrich"
API = "https://api.openalex.org"
MORSE_QUERY = ReferenceQuery(
    raw_citation="Morse, J. (2020). The changing face of qualitative inquiry.",
    title="The changing face of qualitative inquiry",
    authors=("J Morse",),
    year=2020,
)
PONCIN_TITLE = (
    "Harnessing Human-AI Interpretive Difference: "
    "Reflexive, Accountable Computational Interpretive Research"
)


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def _lookup(mailto: str = "", api_key: str = "") -> OpenAlexLookup:
    return OpenAlexLookup(
        httpx.Client(),
        api_base=API,
        mailto=mailto,
        api_key=api_key,
        delay_seconds=0.2,
        sleep=lambda _s: None,
    )


@respx.mock
def test_title_and_year_match():
    route = respx.get(f"{API}/works").respond(json=_fixture("openalex_morse2020.json"))
    assert _lookup().find_doi(MORSE_QUERY) == "10.1177/1609406920909938"
    params = route.calls[0].request.url.params
    assert params["filter"] == (
        "title.search:the changing face of qualitative inquiry,"
        "from_publication_date:2020-01-01,to_publication_date:2020-12-31"
    )
    assert params["per_page"] == "5"
    assert params["sort"] == "relevance_score:desc"


@respx.mock
def test_no_results_retries_without_year_then_none():
    route = respx.get(f"{API}/works").respond(json=_fixture("openalex_poncin.json"))
    query = ReferenceQuery(raw_citation="x", title=PONCIN_TITLE, authors=("E Poncin",), year=2025)
    assert _lookup().find_doi(query) is None
    assert route.call_count == 2
    assert "from_publication_date" not in route.calls[1].request.url.params["filter"]


@respx.mock
def test_results_with_year_do_not_trigger_second_request():
    route = respx.get(f"{API}/works").respond(json=_fixture("openalex_morse2020.json"))
    _lookup().find_doi(MORSE_QUERY)
    assert route.call_count == 1


@respx.mock
def test_no_title_makes_no_request():
    route = respx.get(f"{API}/works")
    assert _lookup().find_doi(ReferenceQuery(raw_citation="Something (2020).")) is None
    assert route.call_count == 0


@respx.mock
def test_commas_removed_from_title_filter():
    route = respx.get(f"{API}/works").respond(json=_fixture("openalex_poncin.json"))
    _lookup().find_doi(ReferenceQuery(raw_citation="x", title=PONCIN_TITLE))
    value = route.calls[0].request.url.params["filter"].removeprefix("title.search:")
    assert "," not in value
    assert "  " not in value


@respx.mock
def test_japanese_title_no_results_is_none():
    respx.get(f"{API}/works").respond(json={"results": []})
    query = ReferenceQuery(raw_citation="x", title="日本語の質的研究の方法論", year=2019)
    assert _lookup().find_doi(query) is None


@respx.mock
def test_year_window_rejects_far_year():
    data = _fixture("openalex_morse2020.json")
    for result in data["results"]:
        result["publication_year"] = 2010
    respx.get(f"{API}/works").respond(json=data)
    assert _lookup().find_doi(MORSE_QUERY) is None


@respx.mock
def test_api_key_and_mailto_only_when_set():
    route = respx.get(f"{API}/works").respond(json={"results": []})
    _lookup().find_doi(MORSE_QUERY)
    params = route.calls[0].request.url.params
    assert "mailto" not in params
    assert "api_key" not in params
    _lookup(mailto="a@b.org", api_key="k").find_doi(MORSE_QUERY)
    params = route.calls[-1].request.url.params
    assert params["mailto"] == "a@b.org"
    assert params["api_key"] == "k"


@respx.mock
def test_non_200_raises_lookup_failed():
    respx.get(f"{API}/works").respond(400, text="bad")
    with pytest.raises(LookupFailed):
        _lookup().find_doi(MORSE_QUERY)


@respx.mock
def test_503_exhausted_raises_transient():
    respx.get(f"{API}/works").respond(503)
    with pytest.raises(TransientHTTPError):
        _lookup().find_doi(MORSE_QUERY)


@respx.mock
def test_sleep_called_before_every_request():
    respx.get(f"{API}/works").respond(json={"results": []})
    sleeps: list[float] = []
    lookup = OpenAlexLookup(
        httpx.Client(),
        api_base=API,
        mailto="",
        api_key="",
        delay_seconds=0.2,
        sleep=sleeps.append,
    )
    lookup.find_doi(MORSE_QUERY)
    assert sleeps == [0.2, 0.2]


@respx.mock
def test_non_json_200_raises_lookup_failed():
    respx.get(f"{API}/works").respond(200, text="<html>nope</html>")
    with pytest.raises(LookupFailed):
        _lookup().find_doi(MORSE_QUERY)


def test_cache_tag_encodes_threshold_and_page_size():
    assert _lookup().cache_tag() == "v1:t78:p5"


@respx.mock
def test_overlong_doi_rejected():
    data = _fixture("openalex_morse2020.json")
    for result in data["results"]:
        result["doi"] = "https://doi.org/10.1177/" + "a" * 260
    respx.get(f"{API}/works").respond(json=data)
    assert _lookup().find_doi(MORSE_QUERY) is None


@respx.mock
def test_relevance_score_breaks_score_tie():
    base = _fixture("openalex_morse2020.json")["results"][0]
    low = {**base, "doi": "https://doi.org/10.1000/low", "relevance_score": 1.0}
    high = {**base, "doi": "https://doi.org/10.1000/high", "relevance_score": 9.0}
    respx.get(f"{API}/works").respond(json={"results": [low, high]})
    assert _lookup().find_doi(MORSE_QUERY) == "10.1000/high"
