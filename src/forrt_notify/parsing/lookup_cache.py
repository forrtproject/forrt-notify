import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.logging import get_logger
from forrt_notify.models.db import DoiLookupCache
from forrt_notify.parsing.matching import DoiLookup, ReferenceQuery


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _squash(value: str | None) -> str:
    return " ".join((value or "").split())


class CachedLookup:
    def __init__(
        self,
        inner: DoiLookup,
        session_factory: sessionmaker[Session],
        *,
        miss_ttl: timedelta,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._inner = inner
        self._session_factory = session_factory
        self._miss_ttl = miss_ttl
        self._now = now
        self.name = inner.name
        self.hits = 0
        self.misses = 0

    def cache_tag(self) -> str:
        return self._inner.cache_tag()

    def query_key(self, query: ReferenceQuery) -> str:
        payload = {
            "tag": self._inner.cache_tag(),
            "raw_citation": _squash(query.raw_citation),
            "title": _squash(query.title),
            "authors": [_squash(a) for a in query.authors],
            "year": query.year,
        }
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()

    def find_doi(self, query: ReferenceQuery) -> str | None:
        key = self.query_key(query)
        cached = self._read(key)
        if cached is not None:
            self.hits += 1
            get_logger().debug("lookup_cache_hit", source=self.name)
            return cached[0]
        self.misses += 1
        doi = self._inner.find_doi(query)
        self._write(key, doi)
        return doi

    def _read(self, key: str) -> tuple[str | None] | None:
        try:
            with self._session_factory() as session:
                row = session.get(DoiLookupCache, (self.name, key))
                if row is None:
                    return None
                if row.doi is None and self._now() - row.looked_up_at >= self._miss_ttl:
                    return None
                return (row.doi,)
        except Exception as exc:
            get_logger().warning("lookup_cache_failed", error_type=type(exc).__name__)
            return None

    def _write(self, key: str, doi: str | None) -> None:
        try:
            with self._session_factory.begin() as session:
                session.merge(
                    DoiLookupCache(
                        source=self.name, query_key=key, doi=doi, looked_up_at=self._now()
                    )
                )
        except Exception as exc:
            get_logger().warning("lookup_cache_failed", error_type=type(exc).__name__)
