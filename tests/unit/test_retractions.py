import json
import os
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
import respx

from forrt_notify.checks import load_check
from forrt_notify.checks.base import CheckModule
from forrt_notify.checks.common import self_dois
from forrt_notify.checks.flora_replications import self_dois as reexported_self_dois
from forrt_notify.checks.retraction_data import (
    RetractionDataUnavailable,
    RetractionStatus,
    load_retraction_statuses,
)
from forrt_notify.checks.retractions import RetractionsCheck
from forrt_notify.config import RetractionsSettings, Settings
from forrt_notify.http import build_client
from forrt_notify.models.schemas import (
    ExtractedReference,
    FindingCategory,
    SourceDocument,
    WorkType,
)

FIXTURE = Path(__file__).parent.parent / "fixtures" / "retractions" / "retraction_watch_slice.csv"
STATUSES = load_retraction_statuses(FIXTURE)


def make_doc(**overrides) -> SourceDocument:
    fields = {
        "source": "osf",
        "source_id": "abc12",
        "work_family_id": "fam",
        "work_type": WorkType.PREPRINT,
        "title": "A study",
        "doi": "10.31234/osf.io/abc12",
        "landing_url": "https://osf.io/abc12",
        "published_at": datetime(2026, 1, 1, tzinfo=UTC),
    }
    return SourceDocument(**{**fields, **overrides})


def ref(index: int, doi: str | None, **overrides) -> ExtractedReference:
    fields = {"ref_index": index, "raw_citation": f"raw {index}", "doi": doi}
    return ExtractedReference(**{**fields, **overrides})


def make_check() -> RetractionsCheck:
    return RetractionsCheck(settings=RetractionsSettings(), statuses=STATUSES)


def test_retracted_reference_gives_finding():
    (finding,) = make_check().check(make_doc(), [ref(1, "10.9999/ret.a", match_distance=0.25)])
    assert finding.check_module == "retractions"
    assert finding.category is FindingCategory.CITED_RETRACTION
    assert finding.original_doi == "10.9999/ret.a"
    assert finding.original_citation == "raw 1"
    assert finding.evidence_doi == "10.9999/notice.a"
    assert finding.evidence_url == "https://doi.org/10.9999/notice.a"
    assert finding.confidence == "ungated"
    assert finding.match_distance == 0.25
    assert finding.summary
    assert finding.payload == {"nature": "Retraction", "notice_date": "2020-01-05"}
    json.dumps(finding.payload)


def test_expression_of_concern_gives_finding():
    (finding,) = make_check().check(make_doc(), [ref(1, "10.9999/eoc.b")])
    assert finding.category is FindingCategory.CITED_EXPRESSION_OF_CONCERN
    assert finding.evidence_doi == "10.9999/notice.b"
    assert finding.payload["nature"] == "Expression of concern"


def test_payload_notice_date_none_when_unknown():
    statuses = {"10.1000/x": RetractionStatus("Retraction", "10.1000/n", None)}
    check = RetractionsCheck(settings=RetractionsSettings(), statuses=statuses)
    (finding,) = check.check(make_doc(), [ref(1, "10.1000/x")])
    assert finding.payload["notice_date"] is None


def test_notice_already_cited_gives_none():
    refs = [ref(1, "10.9999/ret.a"), ref(2, "https://doi.org/10.9999/NOTICE.A")]
    assert make_check().check(make_doc(), refs) == []


def test_original_in_self_dois_gives_none():
    doc = make_doc(related_dois=["10.9999/ret.a"])
    assert make_check().check(doc, [ref(1, "10.9999/ret.a")]) == []


def test_notice_in_self_dois_gives_none():
    doc = make_doc(doi="10.9999/notice.a")
    assert make_check().check(doc, [ref(1, "10.9999/ret.a")]) == []


def test_reference_doi_url_form_matches():
    (finding,) = make_check().check(make_doc(), [ref(1, "https://doi.org/10.9999/RET.A")])
    assert finding.original_doi == "10.9999/ret.a"


def test_same_doi_twice_gives_one_finding_with_first_citation():
    findings = make_check().check(
        make_doc(), [ref(2, "10.9999/ret.a", raw_citation="second"), ref(1, "10.9999/ret.a")]
    )
    assert [f.original_citation for f in findings] == ["raw 1"]


def test_reinstated_paper_gives_none():
    assert "10.9999/reinst.c" not in STATUSES
    assert make_check().check(make_doc(), [ref(1, "10.9999/reinst.c")]) == []


def test_unknown_and_missing_dois_give_none():
    assert make_check().check(make_doc(), [ref(1, "10.1000/none"), ref(2, None)]) == []


def test_check_before_data_loaded_raises(tmp_path):
    check = RetractionsCheck(settings=RetractionsSettings(csv_path=str(tmp_path / "r.csv")))
    with pytest.raises(RetractionDataUnavailable):
        check.check(make_doc(), [ref(1, "10.9999/ret.a")])


def test_refresh_is_noop_when_statuses_injected():
    check = make_check()
    check.refresh_reference_data()
    assert len(check.check(make_doc(), [ref(1, "10.9999/ret.a")])) == 1


def test_refresh_with_zero_statuses_raises(tmp_path):
    path = tmp_path / "r.csv"
    path.write_text(FIXTURE.read_text().splitlines()[0] + "\n")
    respx_body = path.read_bytes()
    with respx.mock:
        respx.get("https://example.org/r.csv").mock(
            return_value=httpx.Response(200, content=respx_body)
        )
        settings = RetractionsSettings(
            csv_url="https://example.org/r.csv", csv_path=str(tmp_path / "out.csv")
        )
        with pytest.raises(RetractionDataUnavailable):
            RetractionsCheck(settings=settings).refresh_reference_data()


@respx.mock
def test_owned_client_downloads_and_loads(tmp_path):
    respx.get("https://example.org/r.csv").mock(
        return_value=httpx.Response(200, content=FIXTURE.read_bytes())
    )
    settings = RetractionsSettings(
        csv_url="https://example.org/r.csv", csv_path=str(tmp_path / "r.csv")
    )
    check = RetractionsCheck(settings=settings)
    check.refresh_reference_data()
    assert len(check.check(make_doc(), [ref(1, "10.9999/ret.a")])) == 1


@respx.mock
def test_injected_client_is_not_closed(tmp_path):
    respx.get("https://example.org/r.csv").mock(
        return_value=httpx.Response(200, content=FIXTURE.read_bytes())
    )
    settings = RetractionsSettings(
        csv_url="https://example.org/r.csv", csv_path=str(tmp_path / "r.csv")
    )
    with build_client(timeout=5) as client:
        RetractionsCheck(settings=settings, client=client).refresh_reference_data()
        assert not client.is_closed


def test_registered_through_entry_point(tmp_path):
    settings = Settings(retractions=RetractionsSettings(csv_path=str(tmp_path / "r.csv")))
    module = load_check("retractions", settings=settings)
    assert isinstance(module, CheckModule)
    assert isinstance(module, RetractionsCheck)
    assert module._settings is settings.retractions


def test_self_dois_still_importable_from_flora_module():
    assert reexported_self_dois is self_dois
    assert self_dois(make_doc(related_dois=["https://doi.org/10.1000/A"])) == {
        "10.31234/osf.io/abc12",
        "10.1000/a",
    }


def test_notice_date_is_a_date():
    assert STATUSES["10.9999/ret.a"].notice_date == date(2020, 1, 5)


def test_in_place_retraction_cited_gives_finding():
    statuses = {"10.1000/x": RetractionStatus("Retraction", "10.1000/x", None)}
    check = RetractionsCheck(settings=RetractionsSettings(), statuses=statuses)
    (finding,) = check.check(make_doc(), [ref(1, "10.1000/x")])
    assert finding.category is FindingCategory.CITED_RETRACTION


def test_in_place_expression_of_concern_cited_gives_finding():
    statuses = {"10.1000/x": RetractionStatus("Expression of concern", "10.1000/x", None)}
    check = RetractionsCheck(settings=RetractionsSettings(), statuses=statuses)
    (finding,) = check.check(make_doc(), [ref(1, "10.1000/x")])
    assert finding.category is FindingCategory.CITED_EXPRESSION_OF_CONCERN


def test_in_place_retraction_of_own_preprint_gives_none():
    statuses = {"10.1000/x": RetractionStatus("Retraction", "10.1000/x", None)}
    check = RetractionsCheck(settings=RetractionsSettings(), statuses=statuses)
    assert check.check(make_doc(doi="10.1000/x"), [ref(1, "10.1000/x")]) == []


@respx.mock
def test_stale_copy_kept_when_download_lacks_original_doi_column(tmp_path):
    path = tmp_path / "r.csv"
    path.write_bytes(FIXTURE.read_bytes())
    old = path.stat().st_mtime - 400 * 3600
    os.utime(path, (old, old))
    bad = FIXTURE.read_text().replace("OriginalPaperDOI", "Other")
    respx.get("https://example.org/r.csv").mock(return_value=httpx.Response(200, text=bad))
    settings = RetractionsSettings(csv_url="https://example.org/r.csv", csv_path=str(path))
    check = RetractionsCheck(settings=settings)
    check.refresh_reference_data()
    assert path.read_bytes() == FIXTURE.read_bytes()
    assert len(check.check(make_doc(), [ref(1, "10.9999/ret.a")])) == 1
