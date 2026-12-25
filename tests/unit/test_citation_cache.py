from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from forrt_notify.http import TransientHTTPError
from forrt_notify.models.db import CitationCache
from forrt_notify.parsing.citation_cache import CachedCitations

T0 = datetime(2026, 12, 1, tzinfo=UTC)
TTL = timedelta(days=30)
APA = "Smith, J. (2020). Things. Journal, 1, 1–2."


class Inner:
    def __init__(self, citation: str | None = APA) -> None:
        self.citation = citation
        self.calls = 0
        self.error: Exception | None = None

    def fetch(self, doi: str) -> str | None:
        self.calls += 1
        if self.error:
            raise self.error
        return self.citation


def cached(inner, sf, clock, style="apa"):
    return CachedCitations(inner, sf, style=style, miss_ttl=TTL, now=lambda: clock[0])


def test_citation_is_reused_without_fetching_again(session_factory):
    inner, clock = Inner(), [T0]
    citations = cached(inner, session_factory, clock)
    assert citations.fetch("10.1234/ABC") == APA
    clock[0] = T0 + timedelta(days=365)
    assert citations.fetch("10.1234/abc") == APA
    assert inner.calls == 1


def test_missing_record_is_reused_within_ttl(session_factory):
    inner, clock = Inner(citation=None), [T0]
    citations = cached(inner, session_factory, clock)
    assert citations.fetch("10.1234/abc") is None
    clock[0] = T0 + TTL - timedelta(seconds=1)
    assert citations.fetch("10.1234/abc") is None
    assert inner.calls == 1


def test_missing_record_is_fetched_again_after_ttl(session_factory):
    inner, clock = Inner(citation=None), [T0]
    citations = cached(inner, session_factory, clock)
    citations.fetch("10.1234/abc")
    inner.citation, clock[0] = APA, T0 + TTL
    assert citations.fetch("10.1234/abc") == APA
    assert inner.calls == 2


def test_network_error_is_not_cached(session_factory):
    inner, clock = Inner(), [T0]
    citations = cached(inner, session_factory, clock)
    inner.error = TransientHTTPError("HTTP 429")
    with pytest.raises(TransientHTTPError):
        citations.fetch("10.1234/abc")
    with session_factory() as session:
        assert session.scalars(select(CitationCache)).all() == []
    inner.error = None
    assert citations.fetch("10.1234/abc") == APA


def test_each_style_is_cached_separately(session_factory):
    inner, clock = Inner(), [T0]
    cached(inner, session_factory, clock, style="apa").fetch("10.1234/abc")
    cached(inner, session_factory, clock, style="vancouver").fetch("10.1234/abc")
    assert inner.calls == 2


def test_broken_cache_falls_back_to_fetching(session_factory):
    def broken():
        raise RuntimeError("database gone")

    inner = Inner()
    citations = CachedCitations(inner, broken, style="apa", miss_ttl=TTL)  # type: ignore[arg-type]
    assert citations.fetch("10.1234/abc") == APA
    assert inner.calls == 1


def test_cli_caches_citations_only_when_enabled(session_factory):
    from forrt_notify import cli
    from forrt_notify.config import Settings
    from forrt_notify.parsing import CitationFetcher

    settings = Settings()
    assert isinstance(cli._build_citations(settings, None, session_factory), CachedCitations)
    assert isinstance(cli._build_citations(settings, None), CitationFetcher)
    settings.enrichment.lookup_cache = False
    assert isinstance(cli._build_citations(settings, None, session_factory), CitationFetcher)
