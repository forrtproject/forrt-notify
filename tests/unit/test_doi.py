import pytest

from forrt_notify.doi import MAX_DOI_LENGTH, is_storable_doi, normalize_doi

CASES = [
    pytest.param("10.1234/Example.Article", "10.1234/example.article", id="bare-lowercased"),
    pytest.param("https://doi.org/10.1000/test", "10.1000/test", id="https-doi-org"),
    pytest.param("http://doi.org/10.1000/test", "10.1000/test", id="http-doi-org"),
    pytest.param("https://dx.doi.org/10.1000/test", "10.1000/test", id="https-dx-doi-org"),
    pytest.param("http://dx.doi.org/10.1000/test", "10.1000/test", id="http-dx-doi-org"),
    pytest.param("doi:10.1000/test", "10.1000/test", id="doi-prefix"),
    pytest.param("HTTPS://DOI.ORG/10.1000/Test", "10.1000/test", id="mixed-case-prefix"),
    pytest.param("  10.1000/test  ", "10.1000/test", id="trims-whitespace"),
    pytest.param("10.1038/Nature12373", "10.1038/nature12373", id="lowercases-entire-doi"),
    pytest.param("10.12345/long.path/sub", "10.12345/long.path/sub", id="long-registrant"),
    pytest.param("", None, id="empty-string"),
    pytest.param("not a doi", None, id="random-text"),
    pytest.param("10.12/short", None, id="registrant-too-short"),
    pytest.param("11.1000/wrong", None, id="wrong-prefix"),
    pytest.param("https://doi.org/", None, id="url-prefix-only"),
    pytest.param(
        "10.1037//0022-3514.74.5.1252", "10.1037/0022-3514.74.5.1252", id="doubled-slash-bare"
    ),
    pytest.param(
        "https://doi.org/10.1037//0022-3514.74.5.1252",
        "10.1037/0022-3514.74.5.1252",
        id="doubled-slash-url",
    ),
    pytest.param("https://doi.org/10.1002/job.2278?af=R", "10.1002/job.2278", id="tracking-query"),
    pytest.param(
        "https://doi.org/10.1002/job.2278#abstract", "10.1002/job.2278", id="fragment-anchor"
    ),
    pytest.param(
        "https://doi.org/10.1080/09645292.2010.545518#.Us5z4LSsxK0",
        "10.1080/09645292.2010.545518",
        id="share-fragment",
    ),
    pytest.param(
        "https://doi.org/10.1002%2Fjob.2278%3Faf%3DR",
        "10.1002/job.2278",
        id="percent-encoded-query",
    ),
    pytest.param(
        "https://doi.org/10.1002/job.2278?af=R#abstract",
        "10.1002/job.2278",
        id="query-then-fragment",
    ),
    pytest.param(
        "10.1002/(SICI)1097-0142(19960101)77:1<1::AID-CNCR1>3.0.CO;2-#",
        "10.1002/(sici)1097-0142(19960101)77:1<1::aid-cncr1>3.0.co;2-#",
        id="sici-trailing-hash-kept",
    ),
    pytest.param(
        "info:doi/10.2224/sbp.2008.36.6.753", "10.2224/sbp.2008.36.6.753", id="info-doi-prefix"
    ),
    pytest.param("https://doi.org/?af=R", None, id="only-query-string"),
    pytest.param("10.4806/-66.9036", None, id="coordinate-hyphen-minus"),
    pytest.param("10.4806/+66.9036", None, id="coordinate-plus"),
    pytest.param("10.4806/−66.9036", None, id="coordinate-unicode-minus"),
    pytest.param("10.1063/5.0290984", "10.1063/5.0290984", id="plain-decimal-suffix-1"),
    pytest.param("10.1117/12.818025", "10.1117/12.818025", id="plain-decimal-suffix-2"),
    pytest.param("10.1000/abc​", "10.1000/abc", id="zero-width-space"),
    pytest.param("10.1000/abc.", "10.1000/abc", id="trailing-period"),
    pytest.param("(10.1000/abc),", "10.1000/abc", id="wrapping-punctuation"),
    pytest.param(
        "10.1016/S0021-9258(18)", "10.1016/s0021-9258(18)", id="balanced-closing-paren-kept"
    ),
    pytest.param("10.1000/abc(1)", "10.1000/abc(1)", id="balanced-suffix-paren"),
    pytest.param("10.1000/abc(1)).", "10.1000/abc(1)", id="unbalanced-closer-then-period"),
    pytest.param("(10.1000/abc(1))", "10.1000/abc(1)", id="wrapped-with-inner-parens"),
    pytest.param(None, None, id="none"),
]


@pytest.mark.parametrize(("raw", "expected"), CASES)
def test_normalize_doi(raw: str | None, expected: str | None) -> None:
    assert normalize_doi(raw) == expected


@pytest.mark.parametrize(
    ("doi", "expected"),
    [
        ("10.1234/abc", True),
        ("10.1234/" + "a" * (MAX_DOI_LENGTH - 8), True),
        ("10.1234/" + "a" * (MAX_DOI_LENGTH - 7), False),
        ("10.1234/a b", False),
        ("10.1234/a\tb", False),
    ],
)
def test_is_storable_doi(doi, expected):
    assert is_storable_doi(doi) is expected
