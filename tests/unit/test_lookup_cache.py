from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from forrt_notify.http import TransientHTTPError
from forrt_notify.models.db import Base, DoiLookupCache, make_session_factory
from forrt_notify.parsing.lookup_cache import CachedLookup
from forrt_notify.parsing.matching import LookupFailed, ReferenceQuery

T0 = datetime(2026, 12, 1, tzinfo=UTC)
TTL = timedelta(days=30)
QUERY = ReferenceQuery(raw_citation="Smith (2020). Things.", title="Things", year=2020)


class Inner:
    name = "crossref"

    def __init__(self, doi: str | None = "10.1234/abc", tag: str = "v1:t78:r30") -> None:
        self.doi = doi
        self.tag = tag
        self.calls = 0
        self.error: Exception | None = None

    def cache_tag(self) -> str:
        return self.tag

    def find_doi(self, query: ReferenceQuery) -> str | None:
        self.calls += 1
        if self.error:
            raise self.error
        return self.doi


@pytest.fixture
def sf():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return make_session_factory(engine)


def cached(inner, sf, clock):
    return CachedLookup(inner, sf, miss_ttl=TTL, now=lambda: clock[0])


def test_hit_is_reused_without_calling_inner(sf):
    inner, clock = Inner(), [T0]
    lookup = cached(inner, sf, clock)
    assert lookup.find_doi(QUERY) == "10.1234/abc"
    clock[0] = T0 + timedelta(days=365)
    assert lookup.find_doi(QUERY) == "10.1234/abc"
    assert inner.calls == 1
    assert (lookup.hits, lookup.misses) == (1, 1)


def test_miss_within_ttl_is_reused(sf):
    inner, clock = Inner(doi=None), [T0]
    lookup = cached(inner, sf, clock)
    assert lookup.find_doi(QUERY) is None
    clock[0] = T0 + TTL - timedelta(seconds=1)
    assert lookup.find_doi(QUERY) is None
    assert inner.calls == 1


def test_miss_past_ttl_calls_again_and_refreshes(sf):
    inner, clock = Inner(doi=None), [T0]
    lookup = cached(inner, sf, clock)
    lookup.find_doi(QUERY)
    clock[0] = T0 + TTL
    inner.doi = "10.1234/new"
    assert lookup.find_doi(QUERY) == "10.1234/new"
    assert inner.calls == 2
    with sf() as s:
        assert s.scalars(select(DoiLookupCache.doi)).all() == ["10.1234/new"]


def test_different_tag_or_query_gives_different_key(sf):
    clock = [T0]
    a = cached(Inner(tag="v1:t78:r30"), sf, clock)
    b = cached(Inner(tag="v1:t80:r30"), sf, clock)
    assert a.query_key(QUERY) != b.query_key(QUERY)
    other = ReferenceQuery(raw_citation=QUERY.raw_citation, title="Things", year=2021)
    assert a.query_key(QUERY) != a.query_key(other)


def test_key_ignores_whitespace_differences(sf):
    lookup = cached(Inner(), sf, [T0])
    spaced = ReferenceQuery(raw_citation=" Smith  (2020).\nThings. ", title="Things ", year=2020)
    assert lookup.query_key(spaced) == lookup.query_key(QUERY)


def test_sources_do_not_share_entries(sf):
    clock = [T0]
    crossref, openalex = Inner(), Inner(doi="10.9/other")
    openalex.name = "openalex"
    assert cached(crossref, sf, clock).find_doi(QUERY) == "10.1234/abc"
    assert cached(openalex, sf, clock).find_doi(QUERY) == "10.9/other"


@pytest.mark.parametrize("error", [LookupFailed("x"), TransientHTTPError("x")])
def test_failures_propagate_and_are_not_stored(sf, error):
    inner = Inner()
    inner.error = error
    lookup = cached(inner, sf, [T0])
    with pytest.raises(type(error)):
        lookup.find_doi(QUERY)
    with sf() as s:
        assert s.scalars(select(DoiLookupCache)).all() == []


def test_db_error_falls_back_to_inner():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    inner = Inner()
    lookup = cached(inner, make_session_factory(engine), [T0])
    assert lookup.find_doi(QUERY) == "10.1234/abc"
    assert lookup.find_doi(QUERY) == "10.1234/abc"
    assert inner.calls == 2
