import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from forrt_notify.config import NotificationSettings
from forrt_notify.models.schemas import Finding, FindingCategory, SourceDocument, WorkType
from forrt_notify.rendering.renderer import render

GOLDEN = Path(__file__).parent.parent / "fixtures" / "rendering"
GOLDEN_SETTINGS = NotificationSettings(
    feedback_base_url="https://feedback.example.org/form",
    unsubscribe_url=(
        "mailto:unsubscribe@example.org?subject=Unsubscribe"
        "&body=Please%20unsubscribe%20me%20from%20FORRT%20Notify%20emails"
    ),
)


def make_doc():
    return SourceDocument(
        source="osf_preprints",
        source_id="abc12",
        work_family_id="abc12",
        work_type=WorkType.PREPRINT,
        provider="psyarxiv",
        title="My title",
        landing_url="https://osf.io/abc12",
        published_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def flora(original="10.1/orig", rep="10.2/rep", cited=False, citation=None, **payload):
    return Finding(
        check_module="flora_replications",
        category=FindingCategory.UNCITED_REPLICATION,
        original_doi=original,
        original_citation=citation or f"Orig et al. (2020). Title. https://doi.org/{original}",
        evidence_doi=rep,
        summary="s",
        confidence="high",
        payload={
            "outcome": "success",
            "apa_ref_r": f"Rep et al. (2021). Replication. https://doi.org/{rep}",
            "title_r": "Rep title",
            "oa_url_r": None,
            "atlas_url": "https://atlas.example/x",
            "some_replications_cited": cited,
            "type": "replication",
        }
        | payload,
    )


def notice(category, original="10.3/o", notice_doi="10.4/n", date=None):
    return Finding(
        check_module="retractions",
        category=category,
        original_doi=original,
        original_citation=f"Cited et al. (2019). Paper {original}.",
        evidence_doi=notice_doi,
        summary="s",
        confidence="ungated",
        payload={"nature": "x", "notice_date": date},
    )


RET = FindingCategory.CITED_RETRACTION
EOC = FindingCategory.CITED_EXPRESSION_OF_CONCERN

SCENARIOS = {
    "flora_only": [flora(oa_url_r="https://oa.example/p")],
    "retraction_only": [notice(RET, date="2024-05-01")],
    "both": [
        notice(RET, date="2024-05-01"),
        notice(EOC, original="10.5/o2", notice_doi="10.6/n2"),
        flora(),
        flora(rep="10.7/rep2", outcome="failure"),
    ],
    "partially_cited": [flora(cited=True)],
    "reproduction": [
        flora(outcome=None),
        flora(
            rep="10.7/repro",
            type="reproduction",
            outcome="computationally reproducible, not checked",
            apa_ref_r="Repro et al. (2022). Reproduction.",
        ),
    ],
}


def check_golden(name, suffix, actual):
    path = GOLDEN / f"{name}.{suffix}"
    if os.environ.get("UPDATE_GOLDEN"):
        path.write_text(actual, encoding="utf-8")
    assert actual == path.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", SCENARIOS)
def test_golden(name):
    rendered = render(make_doc(), SCENARIOS[name], GOLDEN_SETTINGS)
    check_golden(name, "txt", rendered.body_text)
    check_golden(name, "html", rendered.body_html)


def test_notices_section_before_replications():
    text = render(make_doc(), SCENARIOS["both"], NotificationSettings()).body_markdown
    assert text.index("## Retractions") < text.index("## Replication")


def test_untrusted_citation_is_inert():
    evil = "Evil <script>alert(1)</script> [x](http://evil.example)"
    rendered = render(make_doc(), [flora(citation=evil)], NotificationSettings())
    assert "<script>" not in rendered.body_html
    assert 'href="http://evil.example"' not in rendered.body_html
    assert "<script>alert(1)</script>" in rendered.body_text
    assert "x (http://evil.example)" in rendered.body_text


def test_no_trial_language():
    rendered = render(make_doc(), SCENARIOS["both"], NotificationSettings())
    for body in (rendered.body_markdown, rendered.body_html, rendered.body_text):
        assert "conducting a UKRI-funded study" not in body


def test_subject_and_ids_carried():
    findings = SCENARIOS["retraction_only"]
    rendered = render(make_doc(), findings, NotificationSettings())
    assert rendered.subject == "A retraction notice related to a citation in your PsyArXiv preprint"
    assert rendered.source_id == "abc12"
    assert rendered.work_family_id == "abc12"
    assert rendered.landing_url == "https://osf.io/abc12"
    assert rendered.findings == findings


def test_greeting_comes_from_settings():
    settings = NotificationSettings(greeting="Dear Dr Smith,")
    assert render(make_doc(), [flora()], settings).body_text.startswith("Dear Dr Smith,")


def test_blocks_separated_by_blank_lines():
    rendered = render(make_doc(), SCENARIOS["both"], NotificationSettings())
    lines = rendered.body_text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("Cited:") or line.startswith("This message is informational"):
            assert lines[i - 1] == "", line
    assert "\n\n\n" not in rendered.body_text


def test_html_blockquotes_and_valid_small_block():
    html = render(make_doc(), SCENARIOS["both"], NotificationSettings()).body_html
    assert "<blockquote>" in html
    assert "<p><small>" not in html
    assert "font-size: smaller" in html


def test_signature_lines_consecutive_in_text():
    text = render(make_doc(), SCENARIOS["both"], NotificationSettings()).body_text
    assert (
        "Dr Lukas Wallrich, Birkbeck, University of London\n"
        "Dr Lukas Röseler, Münster Center for Open Science, University of Münster\n"
        "Dr Josefina Weinerova, Birkbeck, University of London\n"
        "Keegan Vaz, Technical University Dortmund\n"
        "for the FORRT Notify Collaboration"
    ) in text


def test_no_links_when_unconfigured():
    rendered = render(make_doc(), SCENARIOS["both"], NotificationSettings())
    for body in (rendered.body_markdown, rendered.body_html, rendered.body_text):
        assert "One-click" not in body
        assert "unsubscribe" not in body.lower()
        assert "Helpful" not in body
        assert "consent" not in body
    assert "\n\n\n" not in rendered.body_text
    assert "privacy notice" in rendered.body_text
    assert "https://forrt.org/marco" in rendered.body_text


def test_hostile_greeting_and_provider_are_inert():
    doc = make_doc().model_copy(update={"provider": "<b>x</b>"})
    settings = NotificationSettings(greeting="Dear <img src=x onerror=alert(1)>,")
    html = render(doc, [flora()], settings).body_html
    assert "<img" not in html
    assert "<b>x</b>" not in html


def test_config_urls_are_made_safe_and_server_id_quoted():
    doc = make_doc().model_copy(update={"provider": "a b"})
    settings = NotificationSettings(
        feedback_base_url="https://feedback.example.org/f (x)",
        unsubscribe_url="https://u.example.org/a b",
        privacy_url="https://p.example.org/(p)",
        project_url="https://q.example.org/a b",
    )
    md = render(doc, [flora(atlas_url="https://atlas.example/a b")], settings).body_markdown
    assert "server_id=a%20b" in md
    for raw in ("f (x)", "/a b", "/(p)"):
        assert raw not in md.replace("a b preprint", "")


def test_strip_doi_removes_bare_doi():
    from forrt_notify.rendering.context import strip_doi

    citation = (
        "Author (2014). Title. American Economic Review, 104(9), 2593–2632 10.1257/aer.104.9.2593"
    )
    assert "10.1257" not in strip_doi(citation, "10.1257/AER.104.9.2593")
    assert "10.1257" not in strip_doi("Title 10.1257/aer.104.9.2593.", "10.1257/aer.104.9.2593")


@pytest.mark.parametrize("oa", ["https://doi.org/10.2/rep", "HTTPS://DOI.ORG/10.2/REP"])
def test_oa_link_omitted_when_it_is_the_doi(oa):
    md = render(make_doc(), [flora(oa_url_r=oa)], NotificationSettings()).body_markdown
    assert "Open Access" not in md


def test_oa_link_kept_when_different():
    md = render(make_doc(), [flora(oa_url_r="https://oa.example/p")], NotificationSettings())
    assert "Open Access" in md.body_markdown


def test_feedback_sentence_only_with_feedback_links():
    without = render(make_doc(), [flora()], NotificationSettings()).body_text
    assert "feedback via the links above" not in without
    with_links = render(make_doc(), [flora()], GOLDEN_SETTINGS).body_text
    assert "feedback via the links above" in with_links


def test_embedded_newlines_cannot_inject_heading():
    html = render(make_doc(), [flora(citation="Title\n=====")], NotificationSettings()).body_html
    assert "<h1>" not in html
