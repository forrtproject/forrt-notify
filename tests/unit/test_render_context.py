from datetime import UTC, datetime

import pytest

from forrt_notify.config import NotificationSettings
from forrt_notify.models.schemas import Finding, FindingCategory, SourceDocument, WorkType
from forrt_notify.rendering.context import (
    build_context,
    build_subject,
    doi_url,
    server_name,
    strip_doi,
    work_label,
)

SICI = "10.1002/(sici)1097-4571(199806)49:8<693::aid-asi3>3.0.co;2-o"


def make_doc(work_type=WorkType.PREPRINT, provider="psyarxiv"):
    return SourceDocument(
        source="osf_preprints",
        source_id="abc12",
        work_family_id="abc12",
        work_type=work_type,
        provider=provider,
        title="My title",
        landing_url="https://osf.io/abc12",
        published_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def flora(original="10.1/orig", rep="10.2/rep", **payload):
    return Finding(
        check_module="flora_replications",
        category=FindingCategory.UNCITED_REPLICATION,
        original_doi=original,
        original_citation=f"Orig et al. (2020). Title. https://doi.org/{original}",
        evidence_doi=rep,
        summary="s",
        confidence="high",
        payload={
            "outcome": "success",
            "apa_ref_r": f"Rep (2021). https://doi.org/{rep}",
            "title_r": "Rep title",
            "oa_url_r": None,
            "atlas_url": "https://atlas/x",
            "some_replications_cited": False,
            "type": "replication",
        }
        | payload,
    )


def notice(category, original="10.3/o", notice_doi="10.4/n", date=None):
    return Finding(
        check_module="retractions",
        category=category,
        original_doi=original,
        original_citation=f"Cit {original}",
        evidence_doi=notice_doi,
        summary="s",
        confidence="ungated",
        payload={"nature": "x", "notice_date": date},
    )


RET = FindingCategory.CITED_RETRACTION
EOC = FindingCategory.CITED_EXPRESSION_OF_CONCERN


def test_doi_url_encodes_parentheses():
    url = doi_url(SICI)
    assert "%28" in url and "%29" in url and "%3C" in url
    assert "(" not in url and ")" not in url


def test_subject_variants():
    s = build_subject
    assert s(1, 0, 0, 1, "X") == "A retraction notice related to a citation in your X"
    assert s(2, 0, 0, 2, "X") == "Retraction notices related to citations in your X"
    assert s(0, 1, 0, 1, "X") == "An expression of concern related to a citation in your X"
    assert s(0, 2, 0, 2, "X") == "Expressions of concern related to citations in your X"
    assert s(1, 1, 0, 2, "X").startswith("Retraction notices and expressions of concern related")
    assert s(0, 0, 1, 1, "X") == "A replication attempt related to a citation in your X"
    assert s(0, 0, 3, 2, "X") == "Replication attempts related to citations in your X"
    assert s(1, 0, 1, 2, "X") == (
        "A retraction notice and replication evidence related to citations in your X"
    )
    assert s(0, 2, 2, 1, "X").startswith("Expressions of concern and replication evidence related")


def test_work_label_per_type():
    assert work_label(make_doc()) == "PsyArXiv preprint"
    assert work_label(make_doc(provider=None)) == "OSF Preprints preprint"
    assert work_label(make_doc(WorkType.STAGE1_RR)) == (
        "Stage 1 Registered Report on PCI Registered Reports"
    )
    assert work_label(make_doc(WorkType.PREREGISTRATION)) == "OSF registration"


def test_server_name_map_and_default():
    assert server_name("PsyArXiv") == "PsyArXiv"
    assert server_name("socarxiv") == "SocArXiv"
    assert server_name(None) == "OSF Preprints"
    assert server_name("unknownrxiv") == "unknownrxiv"


def test_group_replications_by_original():
    findings = [
        flora("10.1/a", "10.2/r1"),
        flora("10.1/b", "10.2/r2", apa_ref_r=None, title_r=None),
        flora("10.1/a", "10.2/r3", oa_url_r="https://oa/x y"),
    ]
    ctx = build_context(make_doc(), findings, NotificationSettings())
    assert [o.doi for o in ctx.originals] == ["10.1/a", "10.1/b"]
    assert [r.doi for r in ctx.originals[0].replications] == ["10.2/r1", "10.2/r3"]
    assert ctx.originals[0].replications[0].reference == "Rep (2021)"
    assert ctx.originals[0].replications[1].oa_url == "https://oa/x%20y"
    assert ctx.originals[1].replications[0].reference == "10.2/r2"
    assert ctx.originals[0].replications[0].outcome == "success"
    assert ctx.atlas_url == "https://atlas/x"
    assert ctx.subject == "Replication attempts related to citations in your PsyArXiv preprint"


def test_notices_keep_order_and_kind():
    findings = [
        notice(EOC, "10.3/a", "10.4/a", "2024-01-02"),
        notice(RET, "10.3/b", "10.4/b"),
    ]
    ctx = build_context(make_doc(), findings, NotificationSettings())
    assert [n.kind for n in ctx.notices] == ["expression_of_concern", "retraction"]
    assert ctx.notices[0].date == "2024-01-02"
    assert ctx.notices[1].date is None
    assert ctx.notices[0].notice_url == "https://doi.org/10.4/a"
    assert ctx.notices[0].doi_url == "https://doi.org/10.3/a"
    assert ctx.originals == []


def test_feedback_urls_singular_vs_multiple():
    settings = NotificationSettings(feedback_base_url="https://f.example/form/")
    one = build_context(make_doc(), [flora(), notice(RET, original="10.1/orig")], settings)
    assert (
        one.feedback_helpful_url
        == "https://f.example/form?email_choice=helpful_singular&server_id=psyarxiv"
    )
    assert one.feedback_report_error_url.endswith("report_error_singular&server_id=psyarxiv")
    many = build_context(make_doc(provider=None), [flora(), notice(RET)], settings)
    assert "not_helpful_multiple&server_id=osf_preprints" in many.feedback_not_helpful_url
    assert "email_choice=already_aware&server_id=osf_preprints" in many.feedback_already_aware_url


def test_strip_doi_from_citation():
    assert strip_doi("A. (2020). T. https://doi.org/10.1/x", "10.1/x") == "A. (2020). T"
    assert strip_doi("A. DOI: 10.1/x", "10.1/x") == "A"
    assert strip_doi("plain", "") == "plain"
    ctx = build_context(make_doc(), [flora()], NotificationSettings())
    assert ctx.originals[0].citation == "Orig et al. (2020). Title"


def test_unknown_module_raises():
    bad = flora().model_copy(update={"check_module": "other"})
    with pytest.raises(ValueError):
        build_context(make_doc(), [bad], NotificationSettings())


def test_feedback_url_joins_with_ampersand_when_base_has_query():
    settings = NotificationSettings(feedback_base_url="https://f.example/form?lang=en")
    ctx = build_context(make_doc(), [flora()], settings)
    assert ctx.feedback_helpful_url == (
        "https://f.example/form?lang=en&email_choice=helpful_singular&server_id=psyarxiv"
    )


def test_feedback_urls_empty_when_base_empty():
    ctx = build_context(make_doc(), [flora()], NotificationSettings())
    assert ctx.feedback_helpful_url == ""
    assert ctx.feedback_not_helpful_url == ""
    assert ctx.feedback_already_aware_url == ""
    assert ctx.feedback_report_error_url == ""
    assert ctx.unsubscribe_url == ""


@pytest.mark.parametrize(
    ("types", "kinds", "subject"),
    [
        (["replication"], "replication", "A replication attempt related to"),
        ([None, "replication"], "replication", "Replication attempts related to"),
        (["reproduction"], "reproduction", "A reproduction attempt related to"),
        (
            ["reproduction", "replication"],
            "replication and reproduction",
            "Replication and reproduction attempts related to",
        ),
    ],
)
def test_wording_names_the_kinds_of_evidence(types, kinds, subject):
    findings = [flora(rep=f"10.2/r{n}", type=kind) for n, kind in enumerate(types)]
    ctx = build_context(make_doc(), findings, NotificationSettings())
    assert ctx.evidence_kinds == kinds
    assert ctx.subject.startswith(subject)


@pytest.mark.parametrize(
    ("kind", "outcome", "shown"),
    [
        (
            "replication",
            "statistically successful but flawed",
            "statistically successful but flawed",
        ),
        (
            "reproduction",
            "computationally reproducible, not checked",
            "computationally reproducible, robustness not checked",
        ),
        ("reproduction", "not checked, robust", "computation not checked, robust"),
        (
            "reproduction",
            "computational issues, robustness challenges",
            "computational issues, robustness challenges",
        ),
        ("replication", None, None),
    ],
)
def test_outcome_says_what_was_not_checked(kind, outcome, shown):
    ctx = build_context(make_doc(), [flora(type=kind, outcome=outcome)], NotificationSettings())
    assert ctx.originals[0].replications[0].outcome == shown
