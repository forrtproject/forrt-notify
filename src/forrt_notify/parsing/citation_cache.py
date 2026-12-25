from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.logging import get_logger
from forrt_notify.models.db import CitationCache
from forrt_notify.parsing.enrich import CitationSource


def _utc_now() -> datetime:
    return datetime.now(UTC)


class CachedCitations:
    def __init__(
        self,
        inner: CitationSource,
        session_factory: sessionmaker[Session],
        *,
        style: str,
        miss_ttl: timedelta,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._inner = inner
        self._session_factory = session_factory
        self._style = style
        self._miss_ttl = miss_ttl
        self._now = now

    def fetch(self, doi: str) -> str | None:
        # DOIs are case-insensitive, so one record serves every spelling.
        key = doi.lower()
        cached = self._read(key)
        if cached is not None:
            return cached[0]
        citation = self._inner.fetch(doi)
        self._write(key, citation)
        return citation

    def _read(self, doi: str) -> tuple[str | None] | None:
        try:
            with self._session_factory() as session:
                row = session.get(CitationCache, (doi, self._style))
                if row is None:
                    return None
                if row.citation is None and self._now() - row.fetched_at >= self._miss_ttl:
                    return None
                return (row.citation,)
        except Exception as exc:
            get_logger().warning("citation_cache_failed", error_type=type(exc).__name__)
            return None

    def _write(self, doi: str, citation: str | None) -> None:
        try:
            with self._session_factory.begin() as session:
                session.merge(
                    CitationCache(
                        doi=doi, style=self._style, citation=citation, fetched_at=self._now()
                    )
                )
        except Exception as exc:
            get_logger().warning("citation_cache_failed", error_type=type(exc).__name__)
