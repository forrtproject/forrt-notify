import codecs

import pytest

from forrt_notify.parsing import decode_xml, parse_cached_references
from forrt_notify.parsing.xml_text import XmlDecodeError

LATIN1 = '<?xml version="1.0" encoding="ISO-8859-1"?><a>caf\xe9</a>'


def test_defaults_to_utf8():
    assert decode_xml("<a>café</a>".encode()) == "<a>café</a>"


def test_declared_latin1_is_decoded_and_declaration_rewritten():
    out = decode_xml(LATIN1.encode("latin-1"))
    assert "café" in out
    assert 'encoding="UTF-8"' in out and "ISO-8859-1" not in out


def test_utf8_bom_is_dropped():
    assert decode_xml(codecs.BOM_UTF8 + b"<a>x</a>") == "<a>x</a>"


def test_utf16_bom_wins_over_declaration():
    data = '<?xml version="1.0" encoding="UTF-8"?><a>é</a>'.encode("utf-16")
    assert "é" in decode_xml(data)


def test_single_quoted_declaration():
    out = decode_xml("<?xml version='1.0' encoding='latin-1'?><a>\xe9</a>".encode("latin-1"))
    assert out.startswith("<?xml version='1.0' encoding='UTF-8'?>")


@pytest.mark.parametrize(
    "data",
    [
        b'<?xml version="1.0" encoding="bogus-9"?><a/>',
        b"<a>\xff\xfe</a>",
        b'<?xml encoding="hex"?>',
    ],
)
def test_bad_encoding_or_bytes_raise_value_error(data):
    with pytest.raises(XmlDecodeError):
        decode_xml(data)
    assert issubclass(XmlDecodeError, ValueError)


def test_parse_cached_references_dispatches_and_rejects_unknown():
    jats = (
        "<article><back><ref-list><ref><mixed-citation>A</mixed-citation></ref>"
        "</ref-list></back></article>"
    )
    assert len(parse_cached_references(jats, "jats")) == 1
    with pytest.raises(ValueError):
        parse_cached_references(jats, "pdf")
