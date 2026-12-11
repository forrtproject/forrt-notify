from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx
from thefuzz import fuzz

from forrt_notify.checks import load_check
from forrt_notify.checks.base import CheckModule
from forrt_notify.checks.flora_data import FloraDataUnavailable, FloraPair, load_flora_csv
from forrt_notify.checks.flora_replications import FloraReplicationsCheck, self_dois
from forrt_notify.config import FloraSettings, Settings
from forrt_notify.http import build_client
from forrt_notify.models.schemas import (
    ExtractedReference,
    FindingCategory,
    SourceDocument,
    WorkType,
)

FIXTURE = Path(__file__).parent.parent / "fixtures" / "flora" / "flora_filtered_slice.csv"
KIDD = "10.1126/science.1239918"
PANERO = "10.1037/pspa0000064"
COLLABRA = "10.1525/collabra.117"
ALL_REPLICATIONS = {
    PANERO,
    "10.1038/s41562-018-0399-z",
    "10.1080/02699931.2017.1279591",
    "10.1177/1948550618775410",
    COLLABRA,
}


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


def ref(index: int, doi: str | None, **overrides) -> ExtractedReference:
    fields = {"ref_index": index, "raw_citation": f"raw {index}", "doi": doi}
    return ExtractedReference(**{**fields, **overrides})


def pair(doi_r: str | None, title_r: str | None = "Other title", **overrides) -> FloraPair:
    fields = {
        "doi_o": "10.1000/orig",
        "doi_r": doi_r,
        "apa_ref_o": "Orig (2013)",
        "apa_ref_r": "Rep (2018)",
        "title_r": title_r,
        "outcome": "failed",
        "oa_url_r": None,
    }
    return FloraPair(**{**fields, **overrides})


def kidd_check() -> FloraReplicationsCheck:
    pairs = load_flora_csv(FIXTURE, replications_only=False)
    return FloraReplicationsCheck(settings=FloraSettings(), pairs=pairs)


def simple_check(*pairs: FloraPair) -> FloraReplicationsCheck:
    return FloraReplicationsCheck(settings=FloraSettings(), pairs={"10.1000/orig": list(pairs)})


ORIG = ref(1, "10.1000/orig", doi_source="grobid", match_distance=0.25)


def test_kidd_cited_without_replications_gives_five_findings():
    findings = kidd_check().check(make_doc(), [ref(1, KIDD)])
    assert {f.evidence_doi for f in findings} == ALL_REPLICATIONS
    assert len(findings) == 5
    for f in findings:
        assert f.check_module == "flora_replications"
        assert f.category is FindingCategory.UNCITED_REPLICATION
        assert f.original_doi == KIDD
        assert f.confidence == "ungated"
        assert f.payload["some_replications_cited"] is False
        assert set(f.payload) == {
            "outcome",
            "apa_ref_r",
            "title_r",
            "oa_url_r",
            "atlas_url",
            "some_replications_cited",
            "type",
            "source",
        }
        assert f.payload["atlas_url"] == FloraSettings().atlas_url


def test_one_replication_cited_gives_four_findings_flagged():
    findings = kidd_check().check(make_doc(), [ref(1, KIDD), ref(2, PANERO)])
    assert len(findings) == 4
    assert PANERO not in {f.evidence_doi for f in findings}
    assert all(f.payload["some_replications_cited"] is True for f in findings)


def test_all_replications_cited_gives_none():
    refs = [ref(1, KIDD)] + [ref(i + 2, d) for i, d in enumerate(sorted(ALL_REPLICATIONS))]
    assert kidd_check().check(make_doc(), refs) == []


def test_replication_cited_from_any_source_counts():
    refs = [ref(1, KIDD, doi_source="grobid"), ref(2, COLLABRA, doi_source="crossref")]
    assert len(kidd_check().check(make_doc(), refs)) == 4


def test_no_flora_pairs_for_references_gives_none():
    assert kidd_check().check(make_doc(), [ref(1, "10.9999/unknown"), ref(2, None)]) == []


def test_self_replication_by_doc_doi_dropped():
    check = simple_check(pair("10.31234/osf.io/abc12"))
    assert check.check(make_doc(), [ORIG]) == []


def test_self_replication_by_doc_doi_case_and_prefix_normalised():
    check = simple_check(pair("10.31234/osf.io/abc12"))
    doc = make_doc(doi="https://doi.org/10.31234/OSF.IO/ABC12")
    assert check.check(doc, [ORIG]) == []


def test_self_replication_by_related_doi_dropped():
    check = simple_check(pair("10.1037/vor"), pair("10.1037/other"))
    doc = make_doc(related_dois=["10.1037/VOR"])
    findings = check.check(doc, [ORIG])
    assert [f.evidence_doi for f in findings] == ["10.1037/other"]


def test_self_dois_normalises_and_drops_none():
    doc = make_doc(doi=None, related_dois=["https://doi.org/10.1000/ABC", "not a doi"])
    assert self_dois(doc) == {"10.1000/abc"}


def test_title_guard_drops_matching_title():
    title = "Reading literary fiction and theory of mind: a replication"
    check = simple_check(pair("10.2000/r", title_r=title))
    assert check.check(make_doc(title=title), [ORIG]) == []


DOC_TITLE = "effects of sleep deprivation on memory consolidation in adults"


@pytest.mark.parametrize(
    ("cut", "ratio", "dropped"),
    [(11, 90, True), (12, 89, False)],
)
def test_title_guard_boundary(cut, ratio, dropped):
    title_r = DOC_TITLE[:-cut]
    assert fuzz.token_set_ratio(DOC_TITLE, title_r) == ratio
    findings = simple_check(pair("10.2000/r", title_r=title_r)).check(
        make_doc(title=DOC_TITLE), [ORIG]
    )
    assert (findings == []) is dropped


def test_title_guard_skipped_when_a_title_is_empty():
    check = simple_check(pair("10.2000/r", title_r=None), pair("10.2000/s", title_r=""))
    assert len(check.check(make_doc(title=""), [ORIG])) == 2
    assert len(check.check(make_doc(), [ORIG])) == 2


def test_pair_without_doi_r_skipped():
    check = simple_check(pair(None), pair("10.2000/r"))
    assert [f.evidence_doi for f in check.check(make_doc(), [ORIG])] == ["10.2000/r"]


def test_pair_without_doi_r_does_not_count_as_cited_or_flag():
    assert simple_check(pair(None)).check(make_doc(), [ORIG]) == []


def test_same_doi_referenced_twice_gives_findings_once_with_first_reference():
    first = ref(1, "10.1000/orig", doi_source="grobid", match_distance=0.1)
    second = ref(2, "10.1000/orig", doi_source="crossref", match_distance=0.9)
    findings = simple_check(pair("10.2000/r")).check(make_doc(), [second, first])
    assert len(findings) == 1
    assert findings[0].match_distance == 0.1
    assert findings[0].match_distance == 0.1


def test_evidence_url_prefers_oa_url_then_falls_back_to_doi():
    check = simple_check(
        pair("10.2000/open", oa_url_r="https://example.org/paper.pdf"), pair("10.2000/closed")
    )
    by_doi = {f.evidence_doi: f.evidence_url for f in check.check(make_doc(), [ORIG])}
    assert by_doi == {
        "10.2000/open": "https://example.org/paper.pdf",
        "10.2000/closed": "https://doi.org/10.2000/closed",
    }


def test_original_citation_falls_back_to_raw_citation():
    check = simple_check(pair("10.2000/r", apa_ref_o=None), pair("10.2000/s"))
    citations = {f.evidence_doi: f.original_citation for f in check.check(make_doc(), [ORIG])}
    assert citations == {"10.2000/r": "raw 1", "10.2000/s": "Orig (2013)"}


def test_match_distance_copied_from_reference():
    (finding,) = simple_check(pair("10.2000/r")).check(make_doc(), [ORIG])
    assert finding.match_distance == 0.25
    assert "doi_source" not in finding.payload
    assert finding.payload["outcome"] == "failed"
    assert finding.summary


def test_check_before_data_loaded_raises(tmp_path):
    settings = FloraSettings(csv_path=str(tmp_path / "flora.csv"), use_api=False)
    check = FloraReplicationsCheck(settings=settings)
    with pytest.raises(FloraDataUnavailable):
        check.check(make_doc(), [ORIG])


def test_refresh_is_noop_when_pairs_injected():
    check = simple_check(pair("10.2000/r"))
    check.refresh_reference_data()
    assert len(check.check(make_doc(), [ORIG])) == 1


def test_refresh_loads_from_cache(tmp_path):
    class StubCache:
        def ensure_fresh(self) -> Path:
            return FIXTURE

    check = FloraReplicationsCheck(settings=FloraSettings(use_api=False), cache=StubCache())  # type: ignore[arg-type]
    check.refresh_reference_data()
    assert len(check.check(make_doc(), [ref(1, KIDD)])) == 5


def test_registered_through_entry_point(tmp_path):
    settings = Settings(flora=FloraSettings(csv_path=str(tmp_path / "f.csv")))
    module = load_check("flora_replications", settings=settings)
    assert isinstance(module, CheckModule)
    assert isinstance(module, FloraReplicationsCheck)
    assert module._settings is settings.flora


def test_type_is_copied_into_payload():
    (finding,) = simple_check(pair("10.2000/r", type="replication")).check(make_doc(), [ORIG])
    assert finding.payload["type"] == "replication"


def test_type_is_none_when_column_absent(tmp_path):
    path = tmp_path / "f.csv"
    path.write_text('"doi_o","doi_r","outcome"\n"10.1000/orig","10.2000/r","failed"\n')
    assert load_flora_csv(path, replications_only=False)["10.1000/orig"][0].type is None


def test_refresh_with_zero_pairs_raises(tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_text('"doi_o","doi_r","outcome"\n')

    class EmptyCache:
        def ensure_fresh(self) -> Path:
            return empty

    check = FloraReplicationsCheck(settings=FloraSettings(use_api=False), cache=EmptyCache())  # type: ignore[arg-type]
    with pytest.raises(FloraDataUnavailable):
        check.refresh_reference_data()


@respx.mock
def test_owned_client_follows_redirect_to_valid_csv(tmp_path):
    body = FIXTURE.read_bytes()
    respx.get("https://example.org/flora.csv").mock(
        return_value=httpx.Response(302, headers={"Location": "https://cdn.example.org/f.csv"})
    )
    respx.get("https://cdn.example.org/f.csv").mock(return_value=httpx.Response(200, content=body))
    settings = FloraSettings(
        csv_url="https://example.org/flora.csv", csv_path=str(tmp_path / "f.csv"), use_api=False
    )
    check = FloraReplicationsCheck(settings=settings)
    check.refresh_reference_data()
    assert len(check.check(make_doc(), [ref(1, KIDD)])) == 5


@respx.mock
def test_client_built_with_build_client_follows_redirect(tmp_path):
    respx.get("https://example.org/flora.csv").mock(
        return_value=httpx.Response(302, headers={"Location": "https://cdn.example.org/f.csv"})
    )
    respx.get("https://cdn.example.org/f.csv").mock(
        return_value=httpx.Response(200, content=FIXTURE.read_bytes())
    )
    settings = FloraSettings(
        csv_url="https://example.org/flora.csv", csv_path=str(tmp_path / "f.csv"), use_api=False
    )
    with build_client(timeout=5) as client:
        check = FloraReplicationsCheck(settings=settings, client=client)
        check.refresh_reference_data()
        assert not client.is_closed
    assert len(check.check(make_doc(), [ref(1, KIDD)])) == 5


def test_non_normalised_cited_replication_counts_as_cited():
    refs = [ref(1, KIDD), ref(2, "https://doi.org/10.1525/COLLABRA.117")]
    findings = kidd_check().check(make_doc(), refs)
    assert len(findings) == 4
    assert COLLABRA not in {f.evidence_doi for f in findings}


def test_uppercase_original_doi_still_matches_pairs():
    assert len(kidd_check().check(make_doc(), [ref(1, KIDD.upper())])) == 5
