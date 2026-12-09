import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator

from forrt_notify.doi import normalize_doi
from forrt_notify.models.schemas import ExtractedReference

_TEI = "{http://www.tei-c.org/ns/1.0}"
_ZERO_WIDTH = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
_YEAR = re.compile(r"(?<!\d)(\d{4})(?!\d)")
_BIBL = f"{_TEI}biblStruct"
_ENDERS = " \t\r\n)]}>\"',;"
_CLOSERS = " \t\r\n)]}>\"'"


class TeiParseError(Exception):
    pass


def _walk(el: ET.Element, tag: str) -> Iterator[ET.Element]:
    for child in el:
        if child.tag == _BIBL:
            continue
        if child.tag == f"{_TEI}{tag}":
            yield child
        yield from _walk(child, tag)


def _text(el: ET.Element | None) -> str:
    return (el.text or "").strip() if el is not None else ""


def _raw_citation(bibl: ET.Element) -> str:
    for note in _walk(bibl, "note"):
        if note.get("type") == "raw_reference":
            return " ".join("".join(note.itertext()).split())
    return ""


MAX_DOI_LENGTH = 255


def _doi(bibl: ET.Element) -> str | None:
    for idno in _walk(bibl, "idno"):
        if idno.get("type") == "DOI":
            doi = normalize_doi(idno.text)
            # references.doi is String(255); GROBID can glue a trailing URL onto a DOI.
            if doi and len(doi) <= MAX_DOI_LENGTH and not any(c.isspace() for c in doi):
                return doi
    return None


def _title(bibl: ET.Element) -> str | None:
    for analytic in _walk(bibl, "analytic"):
        for t in analytic.findall(f"{_TEI}title"):
            if t.get("level") == "a" and t.get("type") == "main" and _text(t):
                return _text(t)
    for monogr in _walk(bibl, "monogr"):
        for t in monogr.findall(f"{_TEI}title"):
            if t.get("level") == "m" and _text(t):
                return _text(t)
    return None


def _authors(bibl: ET.Element) -> list[str]:
    names: list[str] = []
    for parent in ("analytic", "monogr"):
        for container in _walk(bibl, parent):
            for pers in container.findall(f"{_TEI}author/{_TEI}persName"):
                surname = _text(pers.find(f".//{_TEI}surname"))
                if not surname:
                    continue
                forename = _text(pers.find(f".//{_TEI}forename"))
                names.append(f"{forename} {surname}" if forename else surname)
    return names


def _to_year(text: str) -> int | None:
    for m in _YEAR.finditer(text):
        if 1000 <= int(m.group(1)) <= 2100:
            return int(m.group(1))
    return None


def _year(bibl: ET.Element) -> int | None:
    for date in _walk(bibl, "date"):
        if date.get("type") == "published" and (year := _to_year(date.get("when", ""))):
            return year
    for date in _walk(bibl, "date"):
        if year := _to_year(date.text or ""):
            return year
    return None


def _right_boundary_ok(rest: str) -> bool:
    if not rest or rest[0] in _ENDERS:
        return True
    stripped = rest.lstrip(".,;:")
    if len(stripped) == len(rest):
        return False
    return not stripped or stripped[0] in _CLOSERS


def _doi_source(doi: str | None, raw: str) -> str | None:
    if doi is None:
        return None
    text = _ZERO_WIDTH.sub("", raw).lower()
    pattern = re.compile(r"\s*".join(re.escape(c) for c in doi))
    for m in pattern.finditer(text):
        left_ok = m.start() == 0 or not re.match(r"[a-z0-9.]", text[m.start() - 1])
        if left_ok and _right_boundary_ok(text[m.end() :]):
            return "raw"
    return "grobid"


def parse_references(tei: str) -> list[ExtractedReference]:
    try:
        root = ET.fromstring(tei)
    except ET.ParseError as exc:
        raise TeiParseError(str(exc)) from exc

    top_level = [bibl for list_bibl in _walk(root, "listBibl") for bibl in list_bibl.findall(_BIBL)]
    refs: list[ExtractedReference] = []
    for index, bibl in enumerate(top_level):
        raw = _raw_citation(bibl)
        doi = _doi(bibl)
        refs.append(
            ExtractedReference(
                ref_index=index,
                raw_citation=raw,
                doi=doi,
                doi_source=_doi_source(doi, raw),
                title=_title(bibl),
                authors=_authors(bibl),
                year=_year(bibl),
            )
        )
    return refs
