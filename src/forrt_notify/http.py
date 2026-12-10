import time
from collections.abc import Callable
from typing import Any

import httpx

from forrt_notify import __version__

USER_AGENT = f"forrt-notify/{__version__} (+https://github.com/forrtproject/forrt-notify)"
MAX_BACKOFF_SECONDS = 60


class TransientHTTPError(Exception):
    pass


def build_client(*, token: str | None = None, timeout: float = 120.0) -> httpx.Client:
    headers = {"User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(headers=headers, timeout=timeout, follow_redirects=True)


def _delay(attempt: int, response: httpx.Response | None) -> float:
    if response is not None:
        retry_after = response.headers.get("Retry-After", "")
        if retry_after.isdigit():
            return float(min(int(retry_after), MAX_BACKOFF_SECONDS))
    return float(min(2**attempt, MAX_BACKOFF_SECONDS))


def get_json(
    client: httpx.Client,
    url: str,
    params: dict[str, Any] | None = None,
    *,
    max_attempts: int = 6,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        response: httpx.Response | None = None
        try:
            response = client.get(url, params=params)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = exc
        else:
            if response.status_code == 429 or response.status_code >= 500:
                last_error = httpx.HTTPStatusError(
                    f"HTTP {response.status_code} for {url}",
                    request=response.request,
                    response=response,
                )
            else:
                response.raise_for_status()
                body: dict[str, Any] = response.json()
                return body
        if attempt < max_attempts:
            sleep(_delay(attempt, response))
    raise TransientHTTPError(f"{url} failed after {max_attempts} attempts: {last_error}")
