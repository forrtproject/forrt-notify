import codecs
import contextlib
import hashlib
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx
from pypdf import PdfReader

from forrt_notify.config import ParsingSettings
from forrt_notify.http import TransientHTTPError, backoff_delay
from forrt_notify.logging import get_logger

FileKind = Literal["pdf", "convertible", "jats", "tei"]
PreparedKind = Literal["pdf", "jats", "tei"]

OLE_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")
ODT_MIMETYPE = b"application/vnd.oasis.opendocument.text"
OFFICE_MIME_TYPES = frozenset(
    {
        "application/msword",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.oasis.opendocument.text",
    }
)
CONVERTIBLE_MIME_TYPES = OFFICE_MIME_TYPES | {
    "text/html",
    "application/xhtml+xml",
    "application/rtf",
    "text/rtf",
    "text/plain",
}
RTF_MAGIC = b"{\\rtf"
TEI_ROOT = "{http://www.tei-c.org/ns/1.0}TEI"
XHTML_ROOT = "{http://www.w3.org/1999/xhtml}html"
JATS_NS_HOST = "jats.nlm.nih.gov"
BOM = b"\xef\xbb\xbf"
TEXT_SNIFF_BYTES = 8192
MIN_PRINTABLE_RATIO = 0.95
WORD_RE = re.compile(r"\b\w+\b", flags=re.UNICODE)
MAX_DOWNLOAD_ATTEMPTS = 6
ZIP_ERRORS = (zipfile.BadZipFile, OSError, zlib.error, RuntimeError, NotImplementedError, EOFError)


class _DeadlineExceeded(Exception):
    pass


class DownloadSkipped(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class PreparedFile:
    path: Path
    file_sha256: str
    kind: PreparedKind
    converted_from: FileKind


@dataclass(frozen=True)
class Skip:
    reason: str


def _zip_has_word_document(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as z:
            return "word/document.xml" in z.namelist()
    except ZIP_ERRORS:
        return False


def _lead(head: bytes) -> bytes:
    return head.removeprefix(BOM).lstrip()


def _is_html_start(lead: bytes) -> bool:
    return lead[:15].lower().startswith((b"<!doctype html", b"<html"))


def _xml_root_kind(path: Path) -> FileKind | None:
    try:
        with path.open("rb") as fh:
            events = ET.iterparse(fh, events=("start",))
            _, root = next(events)
            # A second pull surfaces errors in the first chunk without parsing the tree.
            next(events, None)
    except (ET.ParseError, StopIteration, OSError, ValueError, LookupError):
        return None
    tag = root.tag
    if tag == "article":
        return "jats"
    if tag.startswith("{") and tag.endswith("}article") and JATS_NS_HOST in tag:
        return "jats"
    if tag == TEI_ROOT:
        return "tei"
    return "convertible" if tag == XHTML_ROOT else None


def _looks_like_text(sample: bytes) -> bool:
    if not sample or b"\x00" in sample:
        return False
    try:
        text = codecs.getincrementaldecoder("utf-8")().decode(sample, final=False)
    except UnicodeDecodeError:
        return False
    if not text:
        return False
    printable = sum(1 for ch in text if ch.isprintable() or ch.isspace())
    return printable / len(text) >= MIN_PRINTABLE_RATIO


def _read_prefix(path: Path, size: int) -> bytes:
    with path.open("rb") as fh:
        return fh.read(size)


def sniff_kind(head: bytes, path: Path) -> FileKind | None:
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(OLE_MAGIC):
        return "convertible"
    if head.startswith(b"PK"):
        try:
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
                if "word/document.xml" in names:
                    return "convertible"
                if "mimetype" in names:
                    with z.open("mimetype") as entry:
                        if entry.read(100).strip() == ODT_MIMETYPE:
                            return "convertible"
        except ZIP_ERRORS:
            return None
        return None
    if head.startswith(RTF_MAGIC):
        return "convertible"
    try:
        prefix = _read_prefix(path, TEXT_SNIFF_BYTES)
    except OSError:
        return None
    lead = _lead(prefix)
    if _is_html_start(lead):
        return "convertible"
    if lead.startswith(b"<"):
        return _xml_root_kind(path)
    return "convertible" if _looks_like_text(prefix.removeprefix(BOM)) else None


def _office_extension(path: Path) -> str:
    # soffice picks its import filter partly from the extension.
    head = _read_prefix(path, TEXT_SNIFF_BYTES)
    if head.startswith(OLE_MAGIC):
        return ".doc"
    if head.startswith(b"PK"):
        return ".docx" if _zip_has_word_document(path) else ".odt"
    if head.startswith(RTF_MAGIC):
        return ".rtf"
    return ".html" if _lead(head).startswith(b"<") else ".txt"


def _remove(path: Path) -> None:
    path.unlink(missing_ok=True)


def _stream_once(
    client: httpx.Client,
    url: str,
    dest: Path,
    max_bytes: int,
    deadline: float,
    clock: Callable[[], float],
) -> tuple[str | None, httpx.Response | None]:
    digest = hashlib.sha256()
    written = 0
    with client.stream("GET", url) as response:
        status = response.status_code
        if status in (404, 410):
            raise DownloadSkipped("file_gone")
        if status == 429 or status >= 500:
            return None, response
        if 400 <= status < 500:
            raise DownloadSkipped("file_unavailable")
        response.raise_for_status()
        declared = response.headers.get("Content-Length", "")
        if declared.isdigit() and int(declared) > max_bytes:
            raise DownloadSkipped("too_large")
        with dest.open("wb") as fh:
            for chunk in response.iter_bytes():
                if clock() > deadline:
                    raise _DeadlineExceeded
                written += len(chunk)
                if written > max_bytes:
                    raise DownloadSkipped("too_large")
                digest.update(chunk)
                fh.write(chunk)
    return digest.hexdigest(), None


def download_file(
    client: httpx.Client,
    url: str,
    dest: Path,
    *,
    max_bytes: int,
    max_seconds: float = 300,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    last_error: Exception | None = None
    try:
        for attempt in range(1, MAX_DOWNLOAD_ATTEMPTS + 1):
            retry_response: httpx.Response | None = None
            try:
                sha, retry_response = _stream_once(
                    client, url, dest, max_bytes, clock() + max_seconds, clock
                )
            except _DeadlineExceeded:
                last_error = TimeoutError(f"download exceeded {max_seconds}s")
            except (httpx.TimeoutException, httpx.TransportError, httpx.DecodingError) as exc:
                last_error = exc
            else:
                if sha is not None:
                    return sha
                assert retry_response is not None
                last_error = httpx.HTTPStatusError(
                    f"HTTP {retry_response.status_code} for {url}",
                    request=retry_response.request,
                    response=retry_response,
                )
            if attempt < MAX_DOWNLOAD_ATTEMPTS:
                sleep(backoff_delay(attempt, retry_response))
        raise TransientHTTPError(
            f"{url} failed after {MAX_DOWNLOAD_ATTEMPTS} attempts: {last_error}"
        )
    except BaseException:
        _remove(dest)
        raise


def pdf_length_status(
    path: Path, *, min_pages: int, min_words: int
) -> Literal["ok", "too_short", "unreadable"]:
    try:
        doc = PdfReader(str(path))
        page_count = len(doc.pages)
    except Exception:
        return "unreadable"
    if page_count < min_pages:
        return "too_short"
    word_count = 0
    for page in doc.pages:
        try:
            text = page.extract_text() or ""
        except Exception:
            # Encrypted or malformed font streams: fall back to the page-count heuristic.
            return "ok"
        word_count += len(WORD_RE.findall(text))
        if word_count >= min_words:
            break
    return "ok" if word_count >= min_words else "too_short"


MACOS_SOFFICE = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")


def find_soffice(configured: str) -> str | None:
    if configured:
        return configured
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found is None and MACOS_SOFFICE.is_file():
        return str(MACOS_SOFFICE)
    return found


def _kill_process_tree(proc: subprocess.Popen[bytes]) -> None:
    # start_new_session makes proc.pid the group id even after the leader is reaped.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError, PermissionError):
        proc.kill()


def convert_office_to_pdf(
    src: Path, out_dir: Path, *, soffice_bin: str, timeout_seconds: float
) -> Path | None:
    candidate = out_dir / (src.stem + ".pdf")
    candidate.unlink(missing_ok=True)
    profile_dir = Path(tempfile.mkdtemp(prefix="forrt_soffice_profile_"))
    cmd = [
        soffice_bin,
        "--headless",
        "--nologo",
        "--nolockcheck",
        "--nodefault",
        "--nofirststartwizard",
        "--norestore",
        f"-env:UserInstallation={profile_dir.resolve().as_uri()}",
        "--convert-to",
        "pdf:writer_pdf_Export",
        "--outdir",
        str(out_dir),
        str(src),
    ]
    proc: subprocess.Popen[bytes] | None = None
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True
        )
        proc.communicate(timeout=timeout_seconds)
        if proc.returncode != 0:
            get_logger().warning("office_conversion_failed", returncode=proc.returncode)
            return None
    except subprocess.TimeoutExpired:
        get_logger().warning("office_conversion_timeout", timeout_seconds=timeout_seconds)
        return None
    except OSError as exc:
        get_logger().warning("office_conversion_unavailable", error=str(exc))
        return None
    finally:
        if proc is not None:
            _kill_process_tree(proc)
            proc.wait()
        shutil.rmtree(profile_dir, ignore_errors=True)
    return candidate if candidate.exists() else None


def prepare_file(
    client: httpx.Client,
    url: str,
    workdir: Path,
    settings: ParsingSettings,
    *,
    soffice_bin: str | None,
    sleep: Callable[[float], None] = time.sleep,
    on_convert: Callable[[], None] | None = None,
) -> PreparedFile | Skip:
    workdir.mkdir(parents=True, exist_ok=True)
    downloaded = workdir / "download.bin"
    try:
        sha = download_file(
            client,
            url,
            downloaded,
            max_bytes=settings.max_file_mb * 1024 * 1024,
            max_seconds=settings.download_timeout_seconds,
            sleep=sleep,
        )
    except DownloadSkipped as skipped:
        return Skip(skipped.reason)
    return _finish_prepare(downloaded, sha, workdir, settings, soffice_bin, on_convert)


def prepare_local_file(
    source: Path,
    workdir: Path,
    settings: ParsingSettings,
    *,
    soffice_bin: str | None,
) -> PreparedFile | Skip:
    if source.stat().st_size > settings.max_file_mb * 1024 * 1024:
        return Skip("too_large")
    workdir.mkdir(parents=True, exist_ok=True)
    copied = workdir / "download.bin"
    digest = hashlib.sha256()
    with source.open("rb") as src, copied.open("wb") as dst:
        while chunk := src.read(1024 * 1024):
            digest.update(chunk)
            dst.write(chunk)
    return _finish_prepare(copied, digest.hexdigest(), workdir, settings, soffice_bin)


def _finish_prepare(
    downloaded: Path,
    sha: str,
    workdir: Path,
    settings: ParsingSettings,
    soffice_bin: str | None,
    on_convert: Callable[[], None] | None = None,
) -> PreparedFile | Skip:
    with downloaded.open("rb") as fh:
        kind = sniff_kind(fh.read(16), downloaded)
    if kind is None:
        return Skip("unsupported_format")

    if kind in ("jats", "tei"):
        xml_path = downloaded.with_name("file.xml")
        downloaded.replace(xml_path)
        return PreparedFile(path=xml_path, file_sha256=sha, kind=kind, converted_from=kind)

    if kind == "pdf":
        pdf_path = downloaded.with_name("file.pdf")
        downloaded.replace(pdf_path)
    else:
        if soffice_bin is None:
            return Skip("conversion_unavailable")
        office_path = downloaded.with_name("file" + _office_extension(downloaded))
        downloaded.replace(office_path)
        if on_convert is not None:
            on_convert()
        converted = convert_office_to_pdf(
            office_path,
            workdir,
            soffice_bin=soffice_bin,
            timeout_seconds=settings.soffice_timeout_seconds,
        )
        office_path.unlink(missing_ok=True)
        if converted is None:
            return Skip("conversion_failed")
        pdf_path = converted

    status = pdf_length_status(
        pdf_path, min_pages=settings.min_pdf_pages, min_words=settings.min_pdf_words
    )
    if status == "too_short":
        return Skip("too_short")
    # "unreadable" proceeds so GROBID gets the final say (v1 behaviour).
    return PreparedFile(path=pdf_path, file_sha256=sha, kind="pdf", converted_from=kind)
