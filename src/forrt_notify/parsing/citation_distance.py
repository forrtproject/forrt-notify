import re
import time
import unicodedata
import urllib.parse
from collections.abc import Callable

import httpx
from rapidfuzz.distance import Levenshtein

from forrt_notify.http import request_with_retry
from forrt_notify.logging import get_logger

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_DOI_PREFIX_RE = re.compile(r"\bdoi:\s*10\.[0-9]{4,9}/\S+", re.IGNORECASE)
_BARE_DOI_RE = re.compile(r"10\.[0-9]{4,9}/\S+", re.IGNORECASE)


def _ascii_compact(text: str) -> str:
    text = _URL_RE.sub("", text)
    text = _DOI_PREFIX_RE.sub("", text)
    text = _BARE_DOI_RE.sub("", text)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-zA-Z0-9]", "", text).lower()


def compute_citation_distance(raw_citation: str, formatted_citation: str) -> float:
    a = _ascii_compact(raw_citation or "")
    b = _ascii_compact(formatted_citation or "")
    max_len = max(len(a), len(b))
    if max_len == 0:
        return 0.0
    return min(1.0, Levenshtein.distance(a, b) / max_len)


class CitationFetcher:
    def __init__(
        self,
        client: httpx.Client,
        *,
        url_template: str,
        style: str,
        delay_seconds: float,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._url_template = url_template
        self._style = style
        self._delay = delay_seconds
        self._sleep = sleep

    def fetch(self, doi: str) -> str | None:
        self._sleep(self._delay)
        response = request_with_retry(
            self._client,
            "GET",
            self._url_template.format(doi=urllib.parse.quote(doi, safe="/")),
            headers={"Accept": f"text/x-bibliography; style={self._style}"},
            sleep=self._sleep,
        )
        if response.status_code >= 400:
            get_logger().info("citation_fetch_failed", doi=doi, status=response.status_code)
            return None
        return response.content.decode("utf-8", errors="replace").strip() or None
