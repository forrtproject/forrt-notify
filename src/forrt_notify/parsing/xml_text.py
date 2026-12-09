import codecs
import re

_DECLARATION = re.compile(
    r"""^(<\?xml[^>]*?\bencoding\s*=\s*)(["'])([A-Za-z][A-Za-z0-9._-]*)\2""", re.ASCII
)
_DECLARATION_BYTES = re.compile(
    rb"""^<\?xml[^>]*?\bencoding\s*=\s*["']([A-Za-z][A-Za-z0-9._-]*)["']""", re.ASCII
)
_BOMS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


class XmlDecodeError(ValueError):
    pass


def decode_xml(data: bytes) -> str:
    encoding = next((enc for bom, enc in _BOMS if data.startswith(bom)), None)
    if encoding is None:
        match = _DECLARATION_BYTES.match(data)
        encoding = match.group(1).decode("ascii") if match else "utf-8"
    try:
        text = data.decode(encoding)
    except LookupError as exc:
        raise XmlDecodeError(f"unknown XML encoding {encoding!r}") from exc
    except UnicodeDecodeError as exc:
        raise XmlDecodeError(f"cannot decode XML as {encoding}: {exc}") from exc
    return _DECLARATION.sub(r"\1\2UTF-8\2", text, count=1)
