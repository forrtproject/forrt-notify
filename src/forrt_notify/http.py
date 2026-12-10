import time
from collections.abc import Callable, Container
from typing import Any

import httpx

from forrt_notify import __version__

USER_AGENT = f"forrt-notify/{__version__} (+https://github.com/forrtproject/forrt-notify)"
MAX_BACKOFF_SECONDS = 60


class TransientHTTPError(Exception):
    pass


def build_client(
    *, token: str | None = None, timeout: float = 120.0, mailto: str | None = None
) -> httpx.Client:
    user_agent = USER_AGENT
    if mailto:
        user_agent = f"{USER_AGENT[:-1]}; mailto:{mailto})"
    headers = {"User-Agent": user_agent}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(headers=headers, timeout=timeout, follow_redirects=True)


def backoff_delay(attempt: int, response: httpx.Response | None) -> float:
    if response is not None:
        retry_after = response.headers.get("Retry-After", "")
        if retry_after.isdigit():
            return float(min(int(retry_after), MAX_BACKOFF_SECONDS))
    return float(min(2**attempt, MAX_BACKOFF_SECONDS))


def _is_retryable(status: int, retry_statuses: Container[int] | None) -> bool:
    if retry_statuses is None:
        return status == 429 or status >= 500
    return status in retry_statuses


def request_with_retry(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    retry_statuses: Container[int] | None = None,
    max_attempts: int = 6,
    sleep: Callable[[float], None] = time.sleep,
    **kwargs: Any,
) -> httpx.Response:
    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        response: httpx.Response | None = None
        try:
            response = client.request(method, url, **kwargs)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = exc
        else:
            if not _is_retryable(response.status_code, retry_statuses):
                return response
            last_error = httpx.HTTPStatusError(
                f"HTTP {response.status_code} for {url}",
                request=response.request,
                response=response,
            )
        if attempt < max_attempts:
            sleep(backoff_delay(attempt, response))
    raise TransientHTTPError(f"{url} failed after {max_attempts} attempts: {last_error}")


def get_json(
    client: httpx.Client,
    url: str,
    params: dict[str, Any] | None = None,
    *,
    max_attempts: int = 6,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    response = request_with_retry(
        client, "GET", url, params=params, max_attempts=max_attempts, sleep=sleep
    )
    response.raise_for_status()
    body: dict[str, Any] = response.json()
    return body
