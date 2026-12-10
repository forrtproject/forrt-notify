import time
from pathlib import Path

import pytest

from forrt_notify.parsing import JatsParseError, parse_jats_references

FIXTURES = Path(__file__).parent.parent / "fixtures" / "jats"


def wrap(ref: str, ns: str = "") -> str:
    return f"<article{ns}><back><ref-list>{ref}</ref-list></back></article>"


def test_element_citation_fixture():
    refs = parse_jats_references((FIXTURES / "element_citation_PMC4573467.xml").read_text())
    assert len(refs) == 22
    assert [r.ref_index for r in refs] == list(range(22))
    assert all(r.doi_source == "jats" for r in refs)
    first = refs[0]
    assert first.doi == "10.1155/2011/959248"
    assert first.title == "The molecular pathogenesis of osteosarcoma: a review"
    assert first.year == 2011
    assert first.authors[:2] == ["ML Broadhead", "JC Clark"]
    assert "10.1155" not in first.raw_citation


def test_mixed_citation_fixture():
    refs = parse_jats_references((FIXTURES / "mixed_citation_PMC3257301.xml").read_text())
    assert len(refs) == 44
    assert all(r.doi is None for r in refs)
    assert refs[0].raw_citation == (
        "Gaugler CD, Lebeck L, Nakagaki B, Boush GM. Orientation of the entomogenous nematode "
        "Neoaplectana carpocapsae to carbon dioxide. Environ Entomol. 1980;9:649–652."
    )


def test_printed_doi_in_mixed_citation_is_raw():
    xml = wrap(
        "<ref><mixed-citation>A. Title. doi:10.1234/abc "
        '<pub-id pub-id-type="doi">10.1234/abc</pub-id></mixed-citation></ref>'
    )
    ref = parse_jats_references(xml)[0]
    assert (ref.doi, ref.doi_source) == ("10.1234/abc", "raw")


def test_unprinted_pub_id_in_mixed_citation_is_jats():
    xml = wrap(
        "<ref><mixed-citation>A. Title."
        '<pub-id pub-id-type="doi">10.1234/abc</pub-id></mixed-citation></ref>'
    )
    ref = parse_jats_references(xml)[0]
    assert (ref.doi, ref.doi_source) == ("10.1234/abc", "jats")


def test_pub_id_with_space_before_it_is_still_jats():
    xml = wrap(
        "<ref><mixed-citation>A. Title. "
        '<pub-id pub-id-type="doi">10.1234/abc</pub-id></mixed-citation></ref>'
    )
    ref = parse_jats_references(xml)[0]
    assert (ref.doi, ref.doi_source) == ("10.1234/abc", "jats")
    assert ref.raw_citation == "A. Title. 10.1234/abc"


def test_structured_citation_with_spaced_pub_id_is_jats():
    xml = wrap(
        "<ref><citation>\n <person-group><name><surname>Smith</surname></name></person-group>\n"
        ' <article-title>T</article-title>\n <pub-id pub-id-type="doi">10.1234/abc</pub-id>\n'
        "</citation></ref>"
    )
    ref = parse_jats_references(xml)[0]
    assert (ref.doi, ref.doi_source) == ("10.1234/abc", "jats")


def test_ref_without_citation_and_spaced_pub_id_is_jats():
    xml = wrap('<ref><note>Data <pub-id pub-id-type="doi">10.1234/abc</pub-id></note></ref>')
    assert parse_jats_references(xml)[0].doi_source == "jats"


def test_doi_printed_as_plain_text_outside_pub_id_is_raw():
    xml = wrap(
        "<ref><mixed-citation>A. Title. doi:10.1234/abc "
        '<ext-link ext-link-type="doi" xlink:href="https://doi.org/10.1234/abc">link</ext-link>'
        "</mixed-citation></ref>",
        ' xmlns:xlink="http://www.w3.org/1999/xlink"',
    )
    ref = parse_jats_references(xml)[0]
    assert (ref.doi, ref.doi_source) == ("10.1234/abc", "raw")


def test_ext_link_href_doi():
    xml = wrap(
        '<ref><element-citation><ext-link xmlns:xlink="http://www.w3.org/1999/xlink" '
        'xlink:href="https://doi.org/10.1234/x.y">link</ext-link></element-citation></ref>'
    )
    ref = parse_jats_references(xml)[0]
    assert (ref.doi, ref.doi_source) == ("10.1234/x.y", "jats")


def test_namespaced_root():
    xml = wrap(
        "<ref><element-citation><article-title>T</article-title><year>1999</year></element-citation></ref>",
        ' xmlns="http://jats.nlm.nih.gov"',
    )
    ref = parse_jats_references(xml)[0]
    assert (ref.title, ref.year) == ("T", 1999)


def test_title_falls_back_to_source_and_untyped_person_group():
    xml = wrap(
        "<ref><element-citation><person-group><string-name>A B</string-name>"
        "<name><surname>Smith</surname><given-names>J</given-names></name></person-group>"
        "<source>Journal</source><year>12</year><year>2020</year></element-citation></ref>"
    )
    ref = parse_jats_references(xml)[0]
    assert ref.title == "Journal"
    assert ref.authors == ["A B", "J Smith"]
    assert ref.year == 2020


def test_overlong_doi_dropped():
    long = "10.1234/" + "a" * 300
    xml = wrap(
        f'<ref><element-citation><pub-id pub-id-type="doi">{long}</pub-id></element-citation></ref>'
    )
    ref = parse_jats_references(xml)[0]
    assert (ref.doi, ref.doi_source) == (None, None)


def test_empty_ref_list():
    assert parse_jats_references(wrap("")) == []


def test_malformed_xml():
    with pytest.raises(JatsParseError):
        parse_jats_references("<article><unclosed")


def test_entity_expansion_rejected_quickly():
    body = "&l{p};" * 10
    lols = "".join(f'<!ENTITY l{i} "{body.format(p=i - 1)}">' for i in range(1, 10))
    xml = f'<!DOCTYPE a [<!ENTITY l0 "lol">{lols}]><a>&l9;</a>'
    start = time.monotonic()
    with pytest.raises(JatsParseError):
        parse_jats_references(xml)
    assert time.monotonic() - start < 5


def test_nested_ref_list_counts_each_ref_once():
    xml = wrap(
        "<ref><mixed-citation>A</mixed-citation></ref>"
        "<ref-list><ref><mixed-citation>B</mixed-citation></ref></ref-list>"
        "<ref><mixed-citation>C</mixed-citation></ref>"
    )
    refs = parse_jats_references(xml)
    assert [(r.ref_index, r.raw_citation) for r in refs] == [(0, "A"), (1, "B"), (2, "C")]


def test_ref_without_citation_element_is_kept():
    xml = wrap(
        "<ref><label>1.</label><note>See  the  appendix.</note></ref>"
        "<ref><label>2.</label></ref>"
        '<ref><note>Data <pub-id pub-id-type="doi">10.1234/abc</pub-id></note></ref>'
    )
    refs = parse_jats_references(xml)
    assert [r.raw_citation for r in refs] == ["See the appendix.", "", "Data 10.1234/abc"]
    assert [r.ref_index for r in refs] == [0, 1, 2]
    assert refs[0].doi is None and refs[0].doi_source is None
    assert (refs[2].doi, refs[2].doi_source) == ("10.1234/abc", "jats")
    assert refs[0].title is None and refs[0].authors == [] and refs[0].year is None
