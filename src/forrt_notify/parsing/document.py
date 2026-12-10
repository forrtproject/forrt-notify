from forrt_notify.models.schemas import ExtractedReference
from forrt_notify.parsing.cached import parse_cached_references
from forrt_notify.parsing.downloader import PreparedFile
from forrt_notify.parsing.grobid import GrobidClient, GrobidRejected, TeiCache
from forrt_notify.parsing.jats_parser import JatsParseError
from forrt_notify.parsing.tei_parser import TeiParseError
from forrt_notify.parsing.xml_text import decode_xml


def extract_references(
    prepared: PreparedFile,
    grobid: GrobidClient,
    cache: TeiCache | None,
    cache_key: int | None,
) -> tuple[list[ExtractedReference], str | None, str] | str:
    """Return (references, document text, format), or a skip reason."""
    active = cache if cache_key is not None else None
    sha = prepared.file_sha256
    fmt = "jats" if prepared.kind == "jats" else "tei"
    doc_text: str | None
    if prepared.kind == "pdf":
        doc_text = active.get(cache_key, sha) if active and cache_key is not None else None
        if doc_text is None:
            try:
                doc_text = grobid.process_references(prepared.path.read_bytes())
            except GrobidRejected:
                return "grobid_rejected"
            if doc_text is not None and active and cache_key is not None:
                active.put(cache_key, sha, doc_text)
    else:
        try:
            doc_text = decode_xml(prepared.path.read_bytes())
        except ValueError:
            return f"{fmt}_invalid"
        try:
            parse_cached_references(doc_text, fmt)
        except (TeiParseError, JatsParseError):
            return f"{fmt}_invalid"
        if active and cache_key is not None:
            active.put(cache_key, sha, doc_text, fmt)

    refs: list[ExtractedReference] = []
    if doc_text is not None:
        try:
            refs = parse_cached_references(doc_text, fmt)
        except (TeiParseError, JatsParseError):
            return f"{fmt}_invalid"
    return refs, doc_text, fmt
