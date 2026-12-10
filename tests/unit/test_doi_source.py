import pytest

from forrt_notify.parsing.doi_source import doi_source


def test_none_doi_gives_none():
    assert doi_source(None, "anything", fallback="grobid") is None


def test_absent_doi_uses_fallback():
    assert doi_source("10.1234/abc", "no doi here", fallback="jats") == "jats"


@pytest.mark.parametrize(
    "raw",
    [
        "doi:10.1234/abc",
        "see 10.1234/abc.",
        "(10.1234/abc)",
        "10.1234/abc, 2020",
        "10.1234/\nabc",
        "10.1234/​abc",
    ],
)
def test_printed_doi_is_raw(raw):
    assert doi_source("10.1234/abc", raw, fallback="grobid") == "raw"


@pytest.mark.parametrize("raw", ["10.1234/abcd", "10.1234/abc.5", "x10.1234/abc", "110.1234/abc"])
def test_longer_or_glued_doi_uses_fallback(raw):
    assert doi_source("10.1234/abc", raw, fallback="grobid") == "grobid"
