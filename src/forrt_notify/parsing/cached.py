from forrt_notify.models.schemas import ExtractedReference
from forrt_notify.parsing.jats_parser import parse_jats_references
from forrt_notify.parsing.tei_parser import parse_references


def parse_cached_references(text: str, fmt: str) -> list[ExtractedReference]:
    if fmt == "tei":
        return parse_references(text)
    if fmt == "jats":
        return parse_jats_references(text)
    raise ValueError(f"unknown cached format {fmt!r}")
