from forrt_notify.parsing.cached import parse_cached_references
from forrt_notify.parsing.citation_cache import CachedCitations
from forrt_notify.parsing.citation_distance import CitationFetcher, compute_citation_distance
from forrt_notify.parsing.citation_match import cites_same_work, is_separate_notice
from forrt_notify.parsing.crossref import CrossrefLookup
from forrt_notify.parsing.doi_source import doi_source
from forrt_notify.parsing.downloader import (
    CONVERTIBLE_MIME_TYPES,
    OFFICE_MIME_TYPES,
    DownloadSkipped,
    FileKind,
    PreparedFile,
    Skip,
    convert_office_to_pdf,
    download_file,
    find_soffice,
    pdf_length_status,
    prepare_file,
    prepare_local_file,
    sniff_kind,
)
from forrt_notify.parsing.enrich import CitationSource, build_query, enrich_reference
from forrt_notify.parsing.grobid import GrobidClient, GrobidRejected, TeiCache
from forrt_notify.parsing.jats_parser import JatsParseError, parse_jats_references
from forrt_notify.parsing.lookup_cache import CachedLookup
from forrt_notify.parsing.matching import (
    DoiLookup,
    LookupFailed,
    ReferenceQuery,
    extract_year_from_raw,
)
from forrt_notify.parsing.openalex import OpenAlexLookup
from forrt_notify.parsing.raw_dois import extract_dois, reconcile_doi
from forrt_notify.parsing.tei_parser import TeiParseError, parse_references
from forrt_notify.parsing.xml_text import XmlDecodeError, decode_xml

__all__ = [
    "CONVERTIBLE_MIME_TYPES",
    "OFFICE_MIME_TYPES",
    "CachedCitations",
    "CachedLookup",
    "CitationFetcher",
    "CitationSource",
    "CrossrefLookup",
    "DoiLookup",
    "DownloadSkipped",
    "FileKind",
    "GrobidClient",
    "GrobidRejected",
    "JatsParseError",
    "LookupFailed",
    "OpenAlexLookup",
    "PreparedFile",
    "ReferenceQuery",
    "Skip",
    "TeiCache",
    "TeiParseError",
    "XmlDecodeError",
    "build_query",
    "cites_same_work",
    "compute_citation_distance",
    "convert_office_to_pdf",
    "decode_xml",
    "doi_source",
    "download_file",
    "enrich_reference",
    "extract_dois",
    "extract_year_from_raw",
    "find_soffice",
    "is_separate_notice",
    "parse_cached_references",
    "parse_jats_references",
    "parse_references",
    "pdf_length_status",
    "prepare_file",
    "prepare_local_file",
    "reconcile_doi",
    "sniff_kind",
]
