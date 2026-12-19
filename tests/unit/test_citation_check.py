import pytest

from forrt_notify.config import GatingSettings
from forrt_notify.gating.citation_check import gate_reference
from forrt_notify.http import TransientHTTPError

APA = "Vul, E., & Pashler, H. (2008). Measuring the Crowd Within. Psychological Science, 19(7)."
RIGHT = (
    "Vul, E., and H. Pashler (2008): Measuring the crowd within: Probabilistic representations "
    "within individuals. Psychological Science 19, 645-647."
)
WRONG = "Kelman, H. C. (1989). Crimes of obedience. Yale University Press."


class Citations:
    def __init__(self, result):
        self.result = result
        self.fetched = []

    def fetch(self, doi):
        self.fetched.append(doi)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def decide(raw, distance, citations, doi="10.1/x"):
    decision = gate_reference(raw, doi, distance, citations=citations, settings=GatingSettings())
    return decision.status.value, decision.reason


def test_close_distance_passes():
    assert decide(RIGHT, 0.1, Citations(APA)) == ("auto_pass", "distance_auto_pass")
    assert decide(RIGHT, 0.1, Citations(None)) == ("auto_pass", "distance_auto_pass")


@pytest.mark.parametrize("distance", [None, 0.1, 0.6])
def test_a_correction_of_the_cited_paper_is_rejected_however_close(distance):
    correction = APA.replace("Measuring", "Correction: Measuring")
    assert decide(APA, distance, Citations(correction)) == ("rejected", "separate_notice")
    assert decide(correction, distance, Citations(correction))[0] == "auto_pass"


@pytest.mark.parametrize("distance", [None, 0.6])
def test_lookup_decides_printed_dois_and_distant_matches(distance):
    citations = Citations(APA)
    assert decide(RIGHT, distance, citations) == ("auto_pass", "same_work")
    assert decide(WRONG, distance, citations) == ("rejected", "details_differ")
    assert citations.fetched == ["10.1/x", "10.1/x"]


def test_printed_doi_with_a_near_identical_citation_passes_on_distance():
    assert decide(APA, None, Citations(APA)) == ("auto_pass", "distance_auto_pass")


def test_unavailable_citation_is_rejected():
    assert decide(RIGHT, None, Citations(None)) == ("rejected", "distance_unavailable")
    assert decide(RIGHT, 0.6, Citations(None)) == ("rejected", "distance_too_far")


def test_finding_without_a_reference_uses_its_distance_only():
    citations = Citations(APA)
    assert decide(None, 0.6, citations) == ("rejected", "distance_too_far")
    assert citations.fetched == []


def test_temporary_lookup_failure_is_not_a_rejection():
    with pytest.raises(TransientHTTPError):
        decide(RIGHT, None, Citations(TransientHTTPError("503")))
