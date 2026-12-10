import hashlib
from pathlib import Path

from pdf_factory import make_pdf

from forrt_notify.config import ParsingSettings
from forrt_notify.parsing import PreparedFile, Skip, TeiCache
from forrt_notify.parsing.document import extract_references
from forrt_notify.parsing.downloader import prepare_local_file

FIXTURES = Path(__file__).parent.parent / "fixtures"
SETTINGS = ParsingSettings(min_pdf_pages=2, min_pdf_words=20)


class FakeGrobid:
    def __init__(self, tei: str | None) -> None:
        self.tei = tei
        self.calls = 0

    def process_references(self, pdf: bytes) -> str | None:
        self.calls += 1
        return self.tei


def test_prepare_local_pdf(tmp_path: Path) -> None:
    data = make_pdf(pages=3, words_per_page=50)
    source = tmp_path / "paper.pdf"
    source.write_bytes(data)
    result = prepare_local_file(source, tmp_path / "work", SETTINGS, soffice_bin=None)
    assert isinstance(result, PreparedFile)
    assert result.kind == "pdf"
    assert result.file_sha256 == hashlib.sha256(data).hexdigest()
    assert result.path.parent == tmp_path / "work"
    assert source.exists()


def test_prepare_local_too_short(tmp_path: Path) -> None:
    source = tmp_path / "short.pdf"
    source.write_bytes(make_pdf(pages=1, words_per_page=5))
    result = prepare_local_file(source, tmp_path / "work", SETTINGS, soffice_bin=None)
    assert result == Skip("too_short")


def test_prepare_local_unsupported(tmp_path: Path) -> None:
    source = tmp_path / "blob.bin"
    source.write_bytes(b"\x00\x01\x02\x03" * 100)
    result = prepare_local_file(source, tmp_path / "work", SETTINGS, soffice_bin=None)
    assert result == Skip("unsupported_format")


def test_extract_references_tei_fixture_without_cache(tmp_path: Path) -> None:
    tei = (FIXTURES / "grobid" / "3eazu_v1.tei.xml").read_text(encoding="utf-8")
    pdf = tmp_path / "file.pdf"
    pdf.write_bytes(make_pdf(pages=2, words_per_page=30))
    prepared = PreparedFile(path=pdf, file_sha256="a" * 64, kind="pdf", converted_from="pdf")
    grobid = FakeGrobid(tei)
    result = extract_references(prepared, grobid, None, None)  # type: ignore[arg-type]
    assert not isinstance(result, str)
    refs, doc_text, fmt = result
    assert fmt == "tei"
    assert doc_text == tei
    assert refs
    assert grobid.calls == 1


def test_extract_references_jats(tmp_path: Path) -> None:
    src = FIXTURES / "jats" / "element_citation_PMC4573467.xml"
    prepared = PreparedFile(path=src, file_sha256="b" * 64, kind="jats", converted_from="jats")
    cache = TeiCache(tmp_path / "cache")
    result = extract_references(prepared, FakeGrobid(None), cache, 7)  # type: ignore[arg-type]
    assert not isinstance(result, str)
    refs, _, fmt = result
    assert fmt == "jats"
    assert refs
    assert cache.get(7, "b" * 64, "jats") is not None


def test_prepare_local_too_large(tmp_path: Path) -> None:
    source = tmp_path / "big.pdf"
    source.write_bytes(make_pdf(pages=3, words_per_page=50))
    settings = ParsingSettings(min_pdf_pages=2, min_pdf_words=20, max_file_mb=0)
    result = prepare_local_file(source, tmp_path / "work", settings, soffice_bin=None)
    assert result == Skip("too_large")
