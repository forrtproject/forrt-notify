from forrt_notify.parsing.raw_dois import extract_dois, reconcile_doi

TWO = "Contains two identifiers 10.1111/abcd.1234567 and 10.2222/xyz.9876543"


def test_extract_unique_doi_from_url():
    raw = "Condon, P., & Makransky, J. (2020). ... https://doi.org/10.3389/fpsyg.2020.02249"
    assert extract_dois(raw) == ["10.3389/fpsyg.2020.02249"]


def test_extract_two_dois():
    raw = "See 10.1111/abcd.12345 and also https://doi.org/10.2222/xyz.9876543 for related work."
    assert extract_dois(raw) == ["10.1111/abcd.12345", "10.2222/xyz.9876543"]


def test_extract_drops_implausible_short_suffix():
    assert extract_dois("10.1234/ab") == []


def test_extract_dedupes_and_drops_overlong():
    assert extract_dois("10.1000/abcdef 10.1000/ABCDEF") == ["10.1000/abcdef"]
    assert extract_dois("10.1000/" + "a" * 300) == []


def test_raw_doi_wins_when_parsed_doi_conflicts():
    raw = "Condon, P., & Makransky, J. (2020). Sustainable compassion training... https://doi.org/10.3389/fpsyg.2020.02249"
    assert reconcile_doi("10.1007/s10902-012-9373-z", "grobid", raw) == (
        "10.3389/fpsyg.2020.02249",
        "raw",
    )


def test_parsed_doi_kept_when_among_several_raw_dois():
    assert reconcile_doi("10.1111/abcd.1234567", "raw", TWO) == ("10.1111/abcd.1234567", "raw")


def test_parsed_doi_dropped_when_not_among_several_raw_dois():
    assert reconcile_doi("10.9999/wrong.0000001", "grobid", TWO) == (None, None)


def test_regex_fills_missing_doi_as_raw():
    raw = "Smith (2020). T. https://doi.org/10.1000/abcdef"
    assert reconcile_doi(None, None, raw) == ("10.1000/abcdef", "raw")


def test_no_raw_dois_leaves_parsed_doi():
    assert reconcile_doi("10.1000/abcdef", "grobid", "Smith (2020). T.") == (
        "10.1000/abcdef",
        "grobid",
    )


def test_missing_doi_and_several_raw_dois_stays_missing():
    assert reconcile_doi(None, None, TWO) == (None, None)
