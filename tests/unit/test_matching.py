from forrt_notify.parsing.matching import (
    ReferenceQuery,
    clean_title_text,
    extract_year_from_raw,
    jaccard_similarity,
    journal_matches,
    name_tokens,
    normalize_text,
    subset_inflation_penalty,
    subset_title_hard_cap,
    title_matches,
    tokenize_simple,
    year_within_window,
)


def test_extract_year_prefers_parenthesised():
    assert extract_year_from_raw("Smith 1999 ... (2020). Title 2021") == 2020


def test_extract_year_falls_back_to_last_year():
    assert extract_year_from_raw("Smith 1999 Title 2021") == 2021


def test_extract_year_none():
    assert extract_year_from_raw("") is None
    assert extract_year_from_raw("no year here") is None


def test_title_matches_rejects_short_subset():
    assert title_matches("Inquiry", "The changing face of qualitative inquiry") is False


def test_title_matches_accepts_near_equal():
    assert title_matches(
        "The Changing Face of Qualitative Inquiry", "the changing face of qualitative inquiry."
    )


def test_title_matches_missing_values():
    assert title_matches(None, "x") is False
    assert title_matches("x", None) is True


def test_subset_penalty_for_inflated_candidate():
    penalty = subset_inflation_penalty(
        "deep learning",
        "deep learning proceedings of the international conference",
        min_token_set_ratio=0.0,
    )
    assert penalty > 0


def test_subset_penalty_skipped_below_token_set_ratio():
    assert (
        subset_inflation_penalty("alpha beta", "gamma delta epsilon", min_token_set_ratio=99.0)
        == 0.0
    )


def test_subset_title_hard_cap():
    ref = "deep learning"
    cand = "deep learning with many more words in it"
    assert subset_title_hard_cap(ref, cand, 70.0) == 70.0
    assert subset_title_hard_cap("alpha", "beta gamma", 70.0) is None


def test_year_window_unknown_is_ok():
    assert year_within_window(None, 2020, 1) == (True, None)


def test_year_window_diff():
    assert year_within_window(2019, 2020, 1) == (True, 1)
    assert year_within_window(2018, 2020, 1) == (False, 2)


def test_journal_matches():
    assert journal_matches("J. Foo", "j foo")
    assert not journal_matches("", "x")
    assert not journal_matches("Nature", "Science")


def test_text_helpers():
    assert normalize_text("A &amp; B!") == "ab"
    assert tokenize_simple("Hello, World 2") == ["hello", "world", "2"]
    assert clean_title_text("<i>Hi</i>  &amp; bye") == "Hi & bye"
    assert jaccard_similarity("a b", "b c") == 1 / 3
    assert jaccard_similarity("", "") == 0.0


def test_name_tokens():
    assert name_tokens(["Smith, J.", "", "O'Neil"]) == ["smith", "j", "oneil"]


def test_reference_query_defaults():
    q = ReferenceQuery(raw_citation="x")
    assert q.authors == () and q.year is None and q.title is None
