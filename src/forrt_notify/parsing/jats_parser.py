import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator

from forrt_notify.doi import normalize_doi
from forrt_notify.models.schemas import ExtractedReference
from forrt_notify.parsing.doi_source import doi_source

MAX_DOI_LENGTH = 255
_YEAR = re.compile(r"(?<!\d)(\d{4})(?!\d)")
_CITATION_TAGS = ("mixed-citation", "element-citation", "citation")
_SKIPPED_IN_ELEMENT_CITATION = {"pub-id", "ext-link", "uri", "comment"}
_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"


class JatsParseError(Exception):
    pass


def _local(el: ET.Element) -> str:
    tag = el.tag
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _iter(el: ET.Element, *names: str) -> Iterator[ET.Element]:
    return (e for e in el.iter() if _local(e) in names)


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _full_text(el: ET.Element) -> str:
    return _collapse("".join(el.itertext()))


def _element_citation_text(el: ET.Element) -> str:
    parts: list[str] = []

    def visit(node: ET.Element) -> None:
        if _local(node) in _SKIPPED_IN_ELEMENT_CITATION:
            return
        if node.text:
            parts.append(node.text)
        for child in node:
            visit(child)
            if child.tail:
                parts.append(child.tail)

    visit(el)
    return _collapse(" ".join(parts))


def _doi(citation: ET.Element) -> str | None:
    candidates = [e.text for e in _iter(citation, "pub-id") if e.get("pub-id-type") == "doi"]
    for e in _iter(citation, "ext-link", "uri"):
        href = e.get(_XLINK_HREF) or e.get("href") or ""
        text = "".join(e.itertext())
        candidates.append(href if "doi.org/" in href else text if "doi.org/" in text else None)
    for candidate in candidates:
        doi = normalize_doi(candidate)
        if doi and len(doi) <= MAX_DOI_LENGTH and not any(c.isspace() for c in doi):
            return doi
    return None


def _first_text(citation: ET.Element, *names: str) -> str | None:
    for name in names:
        for el in _iter(citation, name):
            if text := _full_text(el):
                return text
    return None


def _person_name(el: ET.Element) -> str:
    if _local(el) == "string-name":
        return _full_text(el)
    surname = _first_text(el, "surname") or ""
    given = _first_text(el, "given-names") or ""
    return _collapse(f"{given} {surname}")


def _authors(citation: ET.Element) -> list[str]:
    groups = list(_iter(citation, "person-group"))
    typed = [g for g in groups if g.get("person-group-type") == "author"]
    names: list[str] = []
    for group in typed or groups:
        for child in group:
            if _local(child) in ("name", "string-name") and (name := _person_name(child)):
                names.append(name)
    return names


def _year(citation: ET.Element) -> int | None:
    for el in _iter(citation, "year"):
        for m in _YEAR.finditer(_full_text(el)):
            if 1000 <= int(m.group(1)) <= 2100:
                return int(m.group(1))
    return None


def _refs_in_ref_lists(el: ET.Element, in_list: bool = False) -> Iterator[ET.Element]:
    for child in el:
        name = _local(child)
        if name == "ref" and in_list:
            yield child
        else:
            yield from _refs_in_ref_lists(child, in_list or name == "ref-list")


def _text_without_label(ref: ET.Element) -> str:
    parts = [ref.text or ""]
    for child in ref:
        if _local(child) != "label":
            parts.append("".join(child.itertext()))
        parts.append(child.tail or "")
    return _collapse(" ".join(parts))


def parse_jats_references(xml: str) -> list[ExtractedReference]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise JatsParseError(str(exc)) from exc

    refs: list[ExtractedReference] = []
    for index, ref in enumerate(_refs_in_ref_lists(root)):
        citation = next((c for tag in _CITATION_TAGS for c in _iter(ref, tag)), None)
        if citation is None:
            raw = _text_without_label(ref)
            doi = _doi(ref)
            printed = _element_citation_text(ref)
            refs.append(
                ExtractedReference(
                    ref_index=index,
                    raw_citation=raw,
                    doi=doi,
                    doi_source=doi_source(doi, printed, fallback="jats"),
                    title=None,
                    authors=[],
                    year=None,
                )
            )
            continue
        element_style = _local(citation) == "element-citation"
        raw = _element_citation_text(citation) if element_style else _full_text(citation)
        doi = _doi(citation)
        printed = raw if element_style else _element_citation_text(citation)
        source = "jats" if element_style and doi else doi_source(doi, printed, fallback="jats")
        refs.append(
            ExtractedReference(
                ref_index=index,
                raw_citation=raw,
                doi=doi,
                doi_source=source,
                title=_first_text(citation, "article-title", "chapter-title", "source"),
                authors=_authors(citation),
                year=_year(citation),
            )
        )
    return refs
