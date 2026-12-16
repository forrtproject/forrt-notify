import pytest

from forrt_notify.parsing import cites_same_work

CROWD = (
    "Vul, E., & Pashler, H. (2008). Measuring the Crowd Within. Psychological Science, 19(7), "
    "645–647. https://doi.org/10.1111/j.1467-9280.2008.02136.x"
)
MUSICALITY = (
    "Müllensiefen, D., Gingras, B., Musil, J., & Stewart, L. (2014). The musicality of "
    "non-musicians: An index for assessing musical sophistication in the general population. "
    "PLoS One, 9(2), e89642."
)


@pytest.mark.parametrize(
    ("raw", "apa"),
    [
        pytest.param(
            'Vul, E., and H. Pashler (2008): "Measuring the crowd within: Probabilistic '
            'representations within individuals," Psychological Science, 19(7), 645-647.',
            CROWD,
            id="crossref-drops-the-subtitle",
        ),
        pytest.param(
            'Timothy D Wilson et al. "Just think: The challenges of the disengaged mind". '
            "In: Science 345.6192 (2014), pp. 75-77.",
            "Wilson, T. D., Reinhard, D. A., & Shaked, A. (2014). Just think: The challenges of "
            "the disengaged mind. Science, 345(6192), 75–77.",
            id="et-al",
        ),
        pytest.param(
            "Wynn, K. (1992a). Addition and subtraction by human infants. Nature, 358, 749-750.",
            "Wynn, K. (1992). Addition and subtraction by human infants. Nature, 358, 749–750.",
            id="year-with-a-letter",
        ),
        pytest.param(
            "Murray, D., & Nahmias, E. (2014). Explaining away incompatibilist intuitions.",
            "Murray, D., & Nahmias, E. (2013). Explaining Away Incompatibilist Intuitions. PPR.",
            id="online-first-year",
        ),
        pytest.param(
            "Baron, J., & Szymanska, E. (2011). Heuristics and biases in charity. In The science "
            "of giving (pp. 215-235).",
            "(Ed.). (2011). Heuristics and Biases in Charity. The Science of Giving, 233–254.",
            id="crossref-has-no-author",
        ),
        pytest.param(
            "O'Brien, L. (2010). Tests &amp; measures of children's reading. Reading, 1.",
            "O’Brien, L. (2010). Tests &amp; Measures of Children’s <i>Reading</i>. Reading, 1.",
            id="quotes-and-markup",
        ),
        pytest.param(
            "Doe, J. (2015). A bold claim about memory. Journal, 1, 1-2.",
            "Doe, J. (2015). RETRACTED ARTICLE: A bold claim about memory. Journal, 1, 1–2.",
            id="crossref-marks-the-paper-retracted",
        ),
        pytest.param(
            "Doe, J. (2015). A bold claim about memory. Journal, 1, 1-2.",
            "Doe, J. (2015). WITHDRAWN: A bold claim about memory. Journal, 1, 1–2.",
            id="crossref-marks-the-paper-withdrawn",
        ),
    ],
)
def test_same_work(raw, apa):
    assert cites_same_work(raw, apa)


@pytest.mark.parametrize(
    ("raw", "apa"),
    [
        pytest.param(
            "Kelman, H. C., & Hamilton, V. L. (1989). Crimes of obedience: Toward a social "
            "psychology of authority. Yale University Press. https://doi.org/10.1037/h0040525",
            "Milgram, S. (1963). Behavioral Study of obedience. The Journal of Abnormal and "
            "Social Psychology, 67(4), 371–378. https://doi.org/10.1037/h0040525",
            id="wrong-doi-printed",
        ),
        pytest.param(
            MUSICALITY,
            "(2014). Correction: The Musicality of Non-Musicians: An Index for Assessing Musical "
            "Sophistication in the General Population. PLoS ONE, 9(6), e101091.",
            id="correction-of-the-cited-paper",
        ),
        pytest.param(
            "Doe, J. (2015). A bold claim about memory. Journal, 1, 1-2.",
            "Doe, J. (2016). Retraction: A bold claim about memory. Journal, 2, 9.",
            id="retraction-notice-of-the-cited-paper",
        ),
        pytest.param(
            "Hofstede, G. (1980). Culture's consequences: International differences in "
            "work-related values. Sage.",
            "Gladwin, T. N., & Hofstede, G. (1981). Culture's Consequences: International "
            "Differences in Work-Related Values. The Academy of Management Review, 6(4), 681.",
            id="review-of-the-cited-book",
        ),
        pytest.param(
            "Vul, E., & Pashler, H. (2012). Measuring the crowd within.", CROWD, id="other-year"
        ),
        pytest.param(
            "Reliability, A. (2010). Trust in public institutions.",
            "Li, B. (2010). Trust in Public Institutions. Journal, 1.",
            id="surname-inside-another-word",
        ),
        pytest.param("Berg, J. (1995). Trust.", "Berg, J. (1995). Trust. Games.", id="tiny-title"),
        pytest.param(
            "Vul, E. (2008). Measuring the crowd within.", "not a citation", id="unparsable"
        ),
        pytest.param("", CROWD, id="empty"),
    ],
)
def test_different_work(raw, apa):
    assert not cites_same_work(raw, apa)


def test_a_cited_correction_matches_itself():
    apa = "Smith, J. (2014). Correction: The musicality of non-musicians. PLoS ONE, 9(6)."
    assert cites_same_work(apa, apa)


def test_title_similarity_is_configurable():
    raw = "Vul, E., & Pashler, H. (2008). Measurng the crowd wthin."
    assert cites_same_work(raw, CROWD)
    assert not cites_same_work(raw, CROWD, min_title_similarity=100)
