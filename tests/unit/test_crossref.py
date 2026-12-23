import json
from pathlib import Path

import httpx
import pytest
import respx

from forrt_notify.http import TransientHTTPError
from forrt_notify.parsing.crossref import CrossrefLookup, _build_raw_candidate_doc
from forrt_notify.parsing.matching import LookupFailed, ReferenceQuery

FIXTURES = Path(__file__).parent.parent / "fixtures" / "enrich"
API = "https://api.crossref.org"
RAW_MORSE_NO_URL = (
    "Morse, J. (2020). The changing face of qualitative inquiry. "
    "International Journal of Qualitative Methods, 19."
)
MORSE_QUERY = ReferenceQuery(
    raw_citation=RAW_MORSE_NO_URL,
    title="The changing face of qualitative inquiry",
    authors=("J Morse",),
    year=2020,
)
PONCIN_QUERY = ReferenceQuery(
    raw_citation="Poncin, E. Harnessing Human-AI Interpretive Difference.",
    title=(
        "Harnessing Human-AI Interpretive Difference: "
        "Reflexive, Accountable Computational Interpretive Research"
    ),
    authors=("E Poncin",),
)


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def _lookup(sleeps: list[float] | None = None, mailto: str = "") -> CrossrefLookup:
    sink = sleeps if sleeps is not None else []
    return CrossrefLookup(
        httpx.Client(),
        api_base=API,
        mailto=mailto,
        delay_seconds=0.2,
        sleep=sink.append,
    )


@respx.mock
def test_structured_search_params():
    route = respx.get(f"{API}/works").respond(json=_fixture("crossref_structured_morse2020.json"))
    _lookup().find_doi(MORSE_QUERY)
    params = route.calls[0].request.url.params
    assert params["query.title"] == "The changing face of qualitative inquiry"
    assert params["rows"] == "30"
    assert params["filter"] == "from-pub-date:2020-01-01,until-pub-date:2020-12-31"
    assert params["query.author"] == "J Morse"
    assert "mailto" not in params
    assert "score" in params["select"]


FLASHBULB_QUERY = ReferenceQuery(
    raw_citation="R. Brown, J. Kulik, Flashbulb memories. Cognition 5, 73-99 (1977).",
    title="Flashbulb memories",
    authors=("R Brown", "J Kulik"),
    year=1977,
)


def _flashbulb_item(**changes) -> dict:
    return {
        "DOI": "10.1016/0010-0277(77)90018-x",
        "title": ["Flashbulb memories"],
        "author": [{"given": "Roger", "family": "Brown"}, {"given": "James", "family": "Kulik"}],
        "issued": {"date-parts": [[1977]]},
        "score": 39.6,
    } | changes


@respx.mock
def test_structured_match_accepted_despite_low_crossref_score():
    respx.get(f"{API}/works").respond(json=_only(_flashbulb_item()))
    assert _lookup().find_doi(FLASHBULB_QUERY) == "10.1016/0010-0277(77)90018-x"


@pytest.mark.parametrize(
    "changes",
    [
        {"title": ["Autobiographical memories"]},
        {"author": [{"given": "Ann", "family": "Other"}]},
        {"issued": {"date-parts": [[1990]]}},
    ],
)
@respx.mock
def test_structured_mismatch_rejected_despite_high_crossref_score(changes):
    respx.get(f"{API}/works").respond(json=_only(_flashbulb_item(score=500.0, **changes)))
    assert _lookup().find_doi(FLASHBULB_QUERY) is None


@respx.mock
def test_structured_prefers_closer_match_over_higher_crossref_score():
    items = [
        _flashbulb_item(
            DOI="10.1234/other",
            title=["Flashbulb memories in old age"],
            author=[{"given": "Roger", "family": "Brown"}],
            score=90.0,
        ),
        _flashbulb_item(),
    ]
    respx.get(f"{API}/works").respond(json={"message": {"items": items}})
    assert _lookup().find_doi(FLASHBULB_QUERY) == "10.1016/0010-0277(77)90018-x"


@respx.mock
def test_structured_tie_goes_to_higher_crossref_score():
    items = [_flashbulb_item(DOI="10.1234/low", score=10.0), _flashbulb_item(score=40.0)]
    respx.get(f"{API}/works").respond(json={"message": {"items": items}})
    assert _lookup().find_doi(FLASHBULB_QUERY) == "10.1016/0010-0277(77)90018-x"


@respx.mock
def test_structured_match_returns_normalised_doi():
    respx.get(f"{API}/works").respond(json=_fixture("crossref_structured_poncin.json"))
    assert _lookup().find_doi(PONCIN_QUERY) == "10.31235/osf.io/vbqmj_v1"


@respx.mock
def test_raw_only_uses_bibliographic_search():
    route = respx.get(f"{API}/works").respond(json=_fixture("crossref_biblio_morse2020.json"))
    query = ReferenceQuery(raw_citation=RAW_MORSE_NO_URL, year=2020)
    assert _lookup().find_doi(query) == "10.1177/1609406920909938"
    params = route.calls[0].request.url.params
    assert params["query"] == RAW_MORSE_NO_URL
    assert "query.title" not in params


@respx.mock
def test_empty_structured_falls_back_to_bibliographic():
    empty = {"message": {"items": []}}
    respx.get(f"{API}/works", params={"query.title": MORSE_QUERY.title}).respond(json=empty)
    biblio = respx.get(f"{API}/works", params={"query": RAW_MORSE_NO_URL}).respond(
        json=_fixture("crossref_biblio_morse2020.json")
    )
    assert _lookup().find_doi(MORSE_QUERY) == "10.1177/1609406920909938"
    assert biblio.call_count == 1


@respx.mock
def test_nothing_to_search_makes_no_request():
    route = respx.get(f"{API}/works").respond(json={})
    assert _lookup().find_doi(ReferenceQuery(raw_citation="  ")) is None
    assert route.call_count == 0


@respx.mock
def test_400_raises_lookup_failed_after_both_searches():
    route = respx.get(f"{API}/works").respond(400, text="bad")
    with pytest.raises(LookupFailed):
        _lookup().find_doi(PONCIN_QUERY)
    assert route.call_count == 2


@respx.mock
def test_failed_structured_search_still_falls_back_to_raw():
    items = _only(_structured_item("10.1234/a", 90.0))
    calls = iter([httpx.Response(400), httpx.Response(200, json=items)])
    respx.get(f"{API}/works").mock(side_effect=lambda req: next(calls))
    query = ReferenceQuery(raw_citation="Some Exact Title", title="Other")
    assert _lookup().find_doi(query) == "10.1234/a"


@respx.mock
def test_503_exhausted_raises_transient():
    respx.get(f"{API}/works").respond(503)
    with pytest.raises(TransientHTTPError):
        _lookup().find_doi(PONCIN_QUERY)


@respx.mock
def test_mailto_sent_when_configured():
    route = respx.get(f"{API}/works").respond(json=_fixture("crossref_structured_poncin.json"))
    _lookup(mailto="me@example.org").find_doi(PONCIN_QUERY)
    assert route.calls[0].request.url.params["mailto"] == "me@example.org"


@respx.mock
def test_sleeps_before_each_request():
    respx.get(f"{API}/works").respond(json={"message": {"items": []}})
    sleeps: list[float] = []
    _lookup(sleeps).find_doi(MORSE_QUERY)
    assert sleeps == [0.2, 0.2]


def _structured_item(doi: str, score: float = 90.0) -> dict:
    return {"DOI": doi, "title": ["Some Exact Title"], "score": score}


def _only(item: dict) -> dict:
    return {"message": {"items": [item]}}


EXACT = ReferenceQuery(raw_citation="x", title="Some Exact Title")


@respx.mock
def test_journal_sent_as_container_title():
    route = respx.get(f"{API}/works").respond(json={"message": {"items": []}})
    _lookup().find_doi(ReferenceQuery(raw_citation="", title="T", journal="J Test"))
    assert route.calls[0].request.url.params["query.container-title"] == "J Test"


@respx.mock
def test_filter_omitted_without_year():
    route = respx.get(f"{API}/works").respond(json={"message": {"items": []}})
    _lookup().find_doi(ReferenceQuery(raw_citation="", title="T"))
    assert "filter" not in route.calls[0].request.url.params


@pytest.mark.parametrize(("score", "expected"), [(39.0, "10.1234/a"), (38.9, None)])
@respx.mock
def test_raw_mode_threshold_boundary(score, expected):
    item = {
        "DOI": "10.1234/a",
        "title": ["Exact raw title words"],
        "score": score,
    }
    respx.get(f"{API}/works").respond(json=_only(item))
    query = ReferenceQuery(raw_citation="Exact raw title words")
    assert _lookup().find_doi(query) == expected


@pytest.mark.parametrize("doi", ["10.1234/" + "a" * 300, "10.1234/ab cd"])
@respx.mock
def test_bad_doi_rejected(doi):
    respx.get(f"{API}/works").respond(json=_only(_structured_item(doi)))
    assert _lookup().find_doi(EXACT) is None


@respx.mock
def test_non_json_200_raises_lookup_failed():
    respx.get(f"{API}/works").respond(200, text="<html>nope</html>")
    with pytest.raises(LookupFailed):
        _lookup().find_doi(PONCIN_QUERY)


@pytest.mark.parametrize("body", [{"message": {"items": "x"}}, []])
@respx.mock
def test_unexpected_shape_raises_lookup_failed(body):
    respx.get(f"{API}/works").respond(json=body)
    with pytest.raises(LookupFailed):
        _lookup().find_doi(PONCIN_QUERY)


@respx.mock
def test_missing_message_is_no_candidates():
    respx.get(f"{API}/works").respond(json={"message": []})
    assert _lookup().find_doi(PONCIN_QUERY) is None


def test_cache_tag_encodes_threshold_and_rows():
    assert _lookup().cache_tag() == "v2:t78:r30"


def test_raw_candidate_doc_skips_non_dict_authors():
    cand = {"title": ["A Title"], "author": ["Smith, J.", {"given": "Jane", "family": "Doe"}]}
    doc = _build_raw_candidate_doc(cand, [])
    assert "Jane Doe" in doc and "Smith" not in doc
