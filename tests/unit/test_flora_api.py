import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx

from forrt_notify.checks.flora_api import FloraApiSource, FloraApiUnavailable
from forrt_notify.checks.flora_data import FloraDataUnavailable
from forrt_notify.checks.flora_replications import FloraReplicationsCheck
from forrt_notify.config import FloraSettings
from forrt_notify.http import build_client
from forrt_notify.models.schemas import ExtractedReference, SourceDocument, WorkType

FIXTURES = Path(__file__).parent.parent / "fixtures" / "flora"
API_FIXTURE = json.loads((FIXTURES / "api_original_lookup_kidd2013.json").read_text())
CSV_FIXTURE = FIXTURES / "flora_filtered_slice.csv"
LOOKUP = "https://rep-api.forrt.org/v1/original-lookup"
KIDD = "10.1126/science.1239918"
CAMERER = "10.1038/s41562-018-0399-z"
PANERO = "10.1037/pspa0000064"
SETTINGS = FloraSettings()


def make_doc(**overrides) -> SourceDocument:
    fields = {
        "source": "osf",
        "source_id": "abc12",
        "work_family_id": "fam",
        "work_type": WorkType.PREPRINT,
        "title": "A study of something unrelated",
        "doi": "10.31234/osf.io/abc12",
        "landing_url": "https://osf.io/abc12",
        "published_at": datetime(2026, 1, 1, tzinfo=UTC),
    }
    return SourceDocument(**{**fields, **overrides})


def ref(index: int, doi: str | None) -> ExtractedReference:
    return ExtractedReference(ref_index=index, raw_citation=f"raw {index}", doi=doi)


def body(result: dict) -> dict:
    return {"results": {KIDD: result}}


def kidd_result(**record) -> dict:
    return {"doi": KIDD, "apa_ref": "Kidd (2013)", "record": record}


def item(doi: str | None, **overrides) -> dict:
    fields = {
        "doi": doi,
        "type": "replication",
        "title": f"Title {doi}",
        "apa_ref": f"Ref {doi}",
        "url": None,
        "outcome": "failed",
    }
    return {**fields, **overrides}


@pytest.fixture
def client():
    with build_client(timeout=5) as c:
        yield c


def source(client, **overrides) -> FloraApiSource:
    kwargs = {
        "api_url": SETTINGS.api_url,
        "batch_size": 50,
        "timeout": 5,
        "sleep": lambda _: None,
    }
    return FloraApiSource(client, **{**kwargs, **overrides})


def check_with(client, *, csv: Path | None = None, **settings) -> FloraReplicationsCheck:
    class StubCache:
        def ensure_fresh(self) -> Path:
            if csv is None:
                raise FloraDataUnavailable("no csv")
            return csv

    return FloraReplicationsCheck(
        settings=FloraSettings(**settings),
        cache=StubCache(),  # type: ignore[arg-type]
        api=source(client),
    )


@respx.mock
def test_kidd_fixture_maps_to_pairs(client):
    respx.get(LOOKUP).mock(return_value=httpx.Response(200, json=API_FIXTURE))
    pairs = source(client).lookup([KIDD])[KIDD]
    assert len(pairs) == 6
    by_doi = {p.doi_r: p for p in pairs}
    assert by_doi[PANERO].outcome == "failed"
    assert by_doi["10.1177/1948550618775410"].outcome == "mixed"
    assert by_doi["10.1525/collabra.117"].outcome == "successful"
    assert by_doi[CAMERER].oa_url_r == "https://osf.io/s73x6"
    assert by_doi[PANERO].oa_url_r is None
    assert by_doi[None].type == "replication"
    assert all(p.doi_o == KIDD and p.apa_ref_o.startswith("Kidd") for p in pairs)
    assert by_doi[PANERO].title_r and by_doi[PANERO].apa_ref_r


@respx.mock
def test_reproductions_and_missing_outcomes_are_kept(client):
    result = kidd_result(
        replications=[item("10.1000/a", outcome=None), item("10.1000/b")],
        reproductions=[
            item("10.1000/c", type="reproduction", outcome="computational issues, not checked")
        ],
    )
    respx.get(LOOKUP).mock(return_value=httpx.Response(200, json=body(result)))
    pairs = source(client).lookup([KIDD])[KIDD]
    assert [(p.doi_r, p.type, p.outcome) for p in pairs] == [
        ("10.1000/a", "replication", None),
        ("10.1000/b", "replication", "failed"),
        ("10.1000/c", "reproduction", "computational issues, not checked"),
    ]


@respx.mock
def test_replications_only_drops_reproductions(client):
    result = kidd_result(
        replications=[item("10.1000/b")],
        reproductions=[item("10.1000/c", type="reproduction")],
    )
    respx.get(LOOKUP).mock(return_value=httpx.Response(200, json=body(result)))
    pairs = source(client, replications_only=True).lookup([KIDD])[KIDD]
    assert [p.doi_r for p in pairs] == ["10.1000/b"]


@respx.mock
def test_batches_of_fifty_are_comma_separated(client):
    route = respx.get(LOOKUP).mock(return_value=httpx.Response(200, json={"results": {}}))
    dois = [f"10.1000/d{n:03d}" for n in range(120)]
    assert source(client).lookup(dois) == {}
    assert route.call_count == 3
    sent = [call.request.url.params["dois"].split(",") for call in route.calls]
    assert [len(batch) for batch in sent] == [50, 50, 20]
    assert sorted(doi for batch in sent for doi in batch) == dois


@pytest.mark.parametrize(
    "record",
    [None, {}, {"replications": [], "reproductions": []}, {"replications": None}],
)
@respx.mock
def test_empty_or_null_record_gives_no_pairs(client, record):
    respx.get(LOOKUP).mock(
        return_value=httpx.Response(200, json=body({"doi": KIDD, "record": record}))
    )
    assert source(client).lookup([KIDD]) == {}


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500),
        httpx.Response(404),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=["unexpected"]),
        httpx.Response(200, json={"results": []}),
    ],
)
@respx.mock
def test_bad_responses_raise_unavailable(client, response):
    respx.get(LOOKUP).mock(return_value=response)
    with pytest.raises(FloraApiUnavailable):
        source(client).lookup([KIDD])


@respx.mock
def test_timeout_raises_unavailable(client):
    respx.get(LOOKUP).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(FloraApiUnavailable):
        source(client).lookup([KIDD])


@respx.mock
def test_check_uses_api_not_csv_pairs(client):
    respx.get(LOOKUP).mock(return_value=httpx.Response(200, json=API_FIXTURE))
    check = check_with(client, csv=CSV_FIXTURE)
    check.refresh_reference_data()
    findings = check.check(make_doc(), [ref(1, KIDD)])
    assert len(findings) == 5
    assert {f.payload["source"] for f in findings} == {"api"}


@respx.mock
def test_csv_url_fills_gap_left_by_api(client, tmp_path):
    csv = tmp_path / "f.csv"
    csv.write_text(
        '"doi_o","doi_r","outcome","oa_url_r"\n'
        f'"{KIDD}","{PANERO}","failed","https://example.org/panero.pdf"\n'
    )
    respx.get(LOOKUP).mock(return_value=httpx.Response(200, json=API_FIXTURE))
    check = check_with(client, csv=csv)
    check.refresh_reference_data()
    by_doi = {f.evidence_doi: f for f in check.check(make_doc(), [ref(1, KIDD)])}
    assert by_doi[PANERO].payload["oa_url_r"] == "https://example.org/panero.pdf"
    assert by_doi[PANERO].evidence_url == "https://example.org/panero.pdf"
    assert by_doi[CAMERER].payload["oa_url_r"] == "https://osf.io/s73x6"


@respx.mock
def test_api_failure_falls_back_to_csv_and_is_not_retried(client):
    route = respx.get(LOOKUP).mock(return_value=httpx.Response(500))
    check = check_with(client, csv=CSV_FIXTURE)
    check.refresh_reference_data()
    first = check.check(make_doc(), [ref(1, KIDD)])
    calls_after_first = route.call_count
    second = check.check(make_doc(), [ref(1, KIDD)])
    assert len(first) == len(second) == 5
    assert {f.payload["source"] for f in first + second} == {"csv"}
    assert route.call_count == calls_after_first


@respx.mock
def test_api_timeout_falls_back_to_csv(client):
    respx.get(LOOKUP).mock(side_effect=httpx.ReadTimeout("slow"))
    check = check_with(client, csv=CSV_FIXTURE)
    check.refresh_reference_data()
    findings = check.check(make_doc(), [ref(1, KIDD)])
    assert {f.payload["source"] for f in findings} == {"csv"}


@respx.mock
def test_api_down_and_csv_missing_raises(client):
    respx.get(LOOKUP).mock(return_value=httpx.Response(500))
    check = check_with(client, csv=None)
    check.refresh_reference_data()
    with pytest.raises(FloraDataUnavailable):
        check.check(make_doc(), [ref(1, KIDD)])


@respx.mock
def test_csv_missing_but_api_works(client):
    respx.get(LOOKUP).mock(return_value=httpx.Response(200, json=API_FIXTURE))
    check = check_with(client, csv=None)
    check.refresh_reference_data()
    assert len(check.check(make_doc(), [ref(1, KIDD)])) == 5


def test_csv_missing_with_api_disabled_raises_on_refresh(client):
    check = check_with(client, csv=None, use_api=False)
    with pytest.raises(FloraDataUnavailable):
        check.refresh_reference_data()


@respx.mock
def test_api_disabled_never_calls_api(client):
    route = respx.get(LOOKUP).mock(return_value=httpx.Response(200, json=API_FIXTURE))
    check = check_with(client, csv=CSV_FIXTURE, use_api=False)
    check.refresh_reference_data()
    findings = check.check(make_doc(), [ref(1, KIDD)])
    assert {f.payload["source"] for f in findings} == {"csv"}
    assert route.call_count == 0


@respx.mock
def test_injected_pairs_skip_api(client):
    route = respx.get(LOOKUP).mock(return_value=httpx.Response(200, json=API_FIXTURE))
    check = FloraReplicationsCheck(settings=SETTINGS, pairs={}, api=source(client))
    assert check.check(make_doc(), [ref(1, KIDD)]) == []
    assert route.call_count == 0


@respx.mock
def test_screens_apply_to_api_pairs(client):
    result = kidd_result(
        replications=[
            item("10.31234/osf.io/abc12"),
            item("10.1000/same", title="A study of something unrelated"),
            item("10.1000/cited"),
            item("10.1000/kept"),
        ]
    )
    respx.get(LOOKUP).mock(return_value=httpx.Response(200, json=body(result)))
    check = check_with(client, csv=None)
    check.refresh_reference_data()
    findings = check.check(make_doc(), [ref(1, KIDD), ref(2, "10.1000/cited")])
    assert [f.evidence_doi for f in findings] == ["10.1000/kept"]
    assert findings[0].payload["some_replications_cited"] is True


@respx.mock
def test_replications_only_setting_reaches_api_source(client):
    result = kidd_result(
        replications=[item("10.1000/b")], reproductions=[item("10.1000/c", type="reproduction")]
    )
    respx.get(LOOKUP).mock(return_value=httpx.Response(200, json=body(result)))
    check = FloraReplicationsCheck(
        settings=FloraSettings(replications_only=True, csv_path="missing.csv"), client=client
    )
    findings = check.check(make_doc(), [ref(1, KIDD)])
    assert [f.evidence_doi for f in findings] == ["10.1000/b"]


@respx.mock
def test_null_record_gives_no_findings(client):
    respx.get(LOOKUP).mock(
        return_value=httpx.Response(200, json=body({"doi": KIDD, "record": None}))
    )
    check = check_with(client, csv=None)
    check.refresh_reference_data()
    assert check.check(make_doc(), [ref(1, KIDD)]) == []
