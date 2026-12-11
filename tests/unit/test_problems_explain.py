import pytest

from forrt_notify.pipeline.problems import explain, explain_stop


@pytest.mark.parametrize(
    ("stage", "reason", "message", "title", "hint"),
    [
        ("parse", "no_file", None, "The preprint has no file on OSF.", None),
        ("parse", "file_gone", None, "The file was removed from OSF.", None),
        (
            "parse",
            "file_unavailable",
            None,
            "OSF could not serve the file.",
            "Usually temporary; retry later.",
        ),
        ("parse", "too_short", None, "The file has too little text to contain references.", None),
        (
            "parse",
            "unreadable",
            None,
            "The PDF has no readable text (it may be scanned).",
            None,
        ),
        ("parse", "unsupported_format", None, "This file type cannot be read.", None),
        (
            "parse",
            "conversion_unavailable",
            None,
            "LibreOffice is not installed, so Word/ODT files cannot be converted.",
            "Install LibreOffice, then retry.",
        ),
        (
            "parse",
            "conversion_failed",
            None,
            "LibreOffice could not convert the file to PDF.",
            None,
        ),
        (
            "parse",
            "grobid_rejected",
            None,
            "GROBID could not extract references from this PDF.",
            None,
        ),
        ("deliver", "delivery_failed", None, "The notification could not be written.", None),
        (
            "enrich",
            "ReadTimeout",
            None,
            "The server took too long to answer.",
            "Usually temporary; retry later.",
        ),
        (
            "parse",
            "ConnectTimeout",
            None,
            "The server took too long to answer.",
            "Usually temporary; retry later.",
        ),
        (
            "parse",
            "TimeoutException",
            None,
            "The server took too long to answer.",
            "Usually temporary; retry later.",
        ),
        (
            "parse",
            "ConnectError",
            None,
            "Could not connect to the server.",
            "Check that GROBID / the network is up.",
        ),
        (
            "enrich",
            "TransientHTTPError",
            "u failed after 3 attempts: 429",
            "Rate limit reached.",
            "The service allows only so many requests a day; add an API key or wait.",
        ),
        (
            "enrich",
            "TransientHTTPError",
            "u asked to retry after 3600s",
            "Rate limit reached.",
            "The service allows only so many requests a day; add an API key or wait.",
        ),
        (
            "enrich",
            "TransientHTTPError",
            "u failed after 3 attempts: 503",
            "The service kept failing.",
            None,
        ),
        (
            "enrich",
            "HTTPStatusError",
            "Client error '404 Not Found' for url 'x'",
            "The server answered with an error (404).",
            None,
        ),
        ("check", "IntegrityError", None, "The database rejected the change.", None),
        ("gate", "OperationalError", None, "The database rejected the change.", None),
        ("parse", "TeiParseError", None, "The extracted references could not be read.", None),
        ("parse", "JatsParseError", None, "The extracted references could not be read.", None),
        ("check", "KeyError", None, "Failed with KeyError", None),
    ],
)
def test_explain(stage, reason, message, title, hint):
    result = explain(stage, reason, message)
    assert (result.title, result.hint) == (title, hint)


def test_too_large_reads_the_configured_limit():
    assert explain("parse", "too_large", None, max_file_mb=12).title == (
        "The file is over the 12 MB limit."
    )


def test_parked_names_the_attempts():
    assert explain("deliver", "parked", None, attempts=3).title == (
        "Delivery failed 3 times, so it was parked."
    )


def test_stop_reasons():
    assert explain_stop("time_budget", None).title == (
        "Ran out of time; the rest continues next run."
    )
    assert explain_stop("reference_data_unavailable", None).title == (
        "The FLORA or Retraction Watch data could not be loaded."
    )
    parse = explain_stop("parse_failed", None)
    assert (parse.title, parse.hint) == (
        "A paper failed to parse and the run stopped.",
        "See Problems.",
    )
    assert explain_stop("delivery_aborted", None).title == "The delivery sink stopped the run."


@pytest.mark.parametrize(
    "detail", ["openalex: 429 Too Many Requests", "openalex asked to retry after 86400s"]
)
def test_lookup_unavailable_quota_hint(detail):
    result = explain_stop("lookup_unavailable", detail)
    assert result.title == "Crossref/OpenAlex lookups failed."
    assert result.hint == (
        "OpenAlex daily limit used up: set ENRICHMENT__OPENALEX_API_KEY or wait until it resets."
    )


def test_lookup_unavailable_without_quota_has_no_hint():
    assert explain_stop("lookup_unavailable", "connection reset").hint is None


def test_doi_containing_429_is_not_rate_limited():
    assert explain("enrich", "TransientHTTPError", "failed for 10.1/x429y").title == (
        "The service kept failing."
    )


def test_rate_limit_hint_names_openalex_only_when_it_was_openalex():
    crossref = explain_stop("lookup_unavailable", "api.crossref.org: 429 Too Many Requests")
    assert crossref.hint is not None and "OpenAlex" not in crossref.hint
    openalex = explain_stop("lookup_unavailable", "api.openalex.org: 429 Too Many Requests")
    assert openalex.hint is not None and "OpenAlex" in openalex.hint
