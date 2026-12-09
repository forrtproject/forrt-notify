from collections import Counter
from pathlib import Path

import pytest

from forrt_notify.parsing import TeiParseError, parse_references

FIXTURES = Path(__file__).parent.parent / "fixtures" / "grobid"
NS = 'xmlns="http://www.tei-c.org/ns/1.0"'


def load(name: str):
    return parse_references((FIXTURES / f"{name}.tei.xml").read_text(encoding="utf-8"))


def tei(*bibls: str) -> str:
    body = "".join(bibls)
    return f"<TEI {NS}><text><back><listBibl>{body}</listBibl></back></text></TEI>"


def bibl(raw: str | None, idno: str | None) -> str:
    note = f'<note type="raw_reference">{raw}</note>' if raw is not None else ""
    doi = f'<idno type="DOI">{idno}</idno>' if idno is not None else ""
    return f"<biblStruct><analytic>{doi}</analytic>{note}</biblStruct>"


def sources(refs):
    return Counter(r.doi_source for r in refs)


@pytest.mark.parametrize(("name", "count"), [("3eazu_v1", 25), ("p6a32_v5", 64), ("f5v4b_v1", 65)])
def test_fixture_invariants(name, count):
    refs = load(name)
    assert len(refs) == count
    assert [r.ref_index for r in refs] == list(range(count))
    assert all(r.raw_citation for r in refs)
    assert all(r.match_distance is None for r in refs)


def test_3eazu():
    refs = load("3eazu_v1")
    assert sources(refs) == Counter({"raw": 23, None: 2})
    assert refs[0].raw_citation == (
        "Braun, V., & Clarke, V. (2021). Thematic analysis: A practical guide. SAGE."
    )
    assert refs[0].doi is None
    assert refs[0].year == 2021


def test_p6a32_has_no_dois():
    assert all(r.doi is None for r in load("p6a32_v5"))


def test_f5v4b():
    refs = load("f5v4b_v1")
    assert sources(refs) == Counter({"raw": 28, "grobid": 3, None: 34})
    first = refs[0]
    assert first.doi == "10.1093/cybsec/tyad020"
    assert first.doi_source == "raw"
    assert first.title == "Bugs in Our Pockets: The Risks of Client-Side Scanning"
    assert first.year == 2024
    assert first.authors[0] == "Harold Abelson"
    assert (refs[39].doi, refs[39].doi_source) == ("10.52922/ti78559", "grobid")
    assert (refs[45].doi, refs[45].doi_source) == ("10.1257/jep.26.3.87", "grobid")


def test_doi_printed_in_raw_is_raw():
    refs = parse_references(
        tei(bibl("Foo (2020). https://doi.org/10.1234/ABC.def", "10.1234/abc.def"))
    )
    assert refs[0].doi == "10.1234/abc.def"
    assert refs[0].doi_source == "raw"


def test_doi_split_by_line_break_is_raw():
    refs = parse_references(tei(bibl("Foo. 10.1234/ab\n c", "10.1234/abc")))
    assert refs[0].doi_source == "raw"


def test_doi_split_by_zero_width_is_raw():
    refs = parse_references(tei(bibl("Foo. 10.1234/ab​c", "10.1234/abc")))
    assert refs[0].doi_source == "raw"


def test_doi_absent_from_raw_is_grobid():
    refs = parse_references(tei(bibl("Foo (2020).", "10.1234/abc")))
    assert refs[0].doi_source == "grobid"


def test_invalid_idno_gives_no_doi():
    refs = parse_references(tei(bibl("Foo", "not-a-doi")))
    assert refs[0].doi is None
    assert refs[0].doi_source is None


@pytest.mark.parametrize("idno", ["10.1234/" + "a" * 248, "10.1234/ab cd", "10.1234/ab\tcd"])
def test_overlong_or_whitespace_doi_is_rejected(idno):
    refs = parse_references(tei(bibl("Foo", idno)))
    assert refs[0].doi is None
    assert refs[0].doi_source is None


def test_doi_at_255_chars_is_kept():
    doi = "10.1234/" + "a" * 247
    assert len(doi) == 255
    assert parse_references(tei(bibl("Foo", doi)))[0].doi == doi


def test_first_valid_idno_wins():
    xml = (
        '<biblStruct><analytic><idno type="DOI">junk</idno>'
        '<idno type="DOI">10.1234/x</idno></analytic>'
        '<note type="raw_reference">Foo</note></biblStruct>'
    )
    assert parse_references(tei(xml))[0].doi == "10.1234/x"


def test_missing_raw_note():
    refs = parse_references(tei(bibl(None, "10.1234/abc")))
    assert refs[0].raw_citation == ""
    assert refs[0].doi_source == "grobid"


def test_empty_list_bibl():
    assert parse_references(tei()) == []


def test_malformed_xml():
    with pytest.raises(TeiParseError):
        parse_references("<TEI><unclosed")


def test_title_falls_back_to_monograph_and_year_to_text():
    xml = (
        '<biblStruct><monogr><title level="m"> A Book </title>'
        "<author><persName><surname>Solo</surname></persName></author>"
        "<imprint><date>Spring 1999</date></imprint></monogr></biblStruct>"
    )
    ref = parse_references(tei(xml))[0]
    assert ref.title == "A Book"
    assert ref.authors == ["Solo"]
    assert ref.year == 1999


@pytest.mark.parametrize(
    "raw",
    ["x 10.1234/abcd", "10.1234/abc.def.", "10.1234/abc-2", "see a10.1234/abc"],
)
def test_longer_doi_in_raw_is_grobid(raw):
    assert parse_references(tei(bibl(raw, "10.1234/abc")))[0].doi_source == "grobid"


@pytest.mark.parametrize(
    "raw",
    [
        "Foo. 10.1234/abc.",
        "Foo (doi:10.1234/abc)",
        "https://doi.org/10.1234/abc, 2020",
        "Foo. 10.1234/ab\n c",
    ],
)
def test_doi_with_boundaries_is_raw(raw):
    assert parse_references(tei(bibl(raw, "10.1234/abc")))[0].doi_source == "raw"


def test_nested_list_bibl_counted_once():
    inner = f"<listBibl>{bibl('Inner', None)}</listBibl>"
    outer = f'<biblStruct><note type="raw_reference">Outer</note>{inner}</biblStruct>'
    refs = parse_references(tei(outer))
    assert [r.raw_citation for r in refs] == ["Outer"]


def test_nested_bibl_struct_does_not_leak_into_parent():
    nested = (
        '<relatedItem><biblStruct><analytic><idno type="DOI">10.1234/zzz</idno>'
        "</analytic></biblStruct></relatedItem>"
    )
    xml = f'<biblStruct><note type="raw_reference">P</note>{nested}</biblStruct>'
    assert parse_references(tei(xml))[0].doi is None


@pytest.mark.parametrize(
    ("date", "year"), [("0000", None), ("12345", None), ("n.d.", None), ("2019a", 2019)]
)
def test_year_range(date, year):
    imprint = f'<imprint><date type="published" when="{date}"/></imprint>'
    xml = f"<biblStruct><monogr>{imprint}</monogr></biblStruct>"
    assert parse_references(tei(xml))[0].year == year
