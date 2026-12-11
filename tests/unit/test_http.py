import httpx
import pytest
import respx

from forrt_notify import __version__
from forrt_notify.http import (
    MAX_BACKOFF_SECONDS,
    TransientHTTPError,
    build_client,
    get_json,
    request_with_retry,
)

URL = "https://api.example.org/x"


def test_build_client_sets_user_agent_and_token():
    client = build_client(token="t0k")
    assert client.headers["User-Agent"] == (
        f"forrt-notify/{__version__} (+https://github.com/forrtproject/forrt-notify)"
    )
    assert client.headers["Authorization"] == "Bearer t0k"
    assert "Authorization" not in build_client().headers


@respx.mock
def test_retries_429_then_503_then_ok():
    route = respx.get(URL).mock(
        side_effect=[
            httpx.Response(429),
            httpx.Response(503),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    sleeps: list[float] = []
    with httpx.Client() as client:
        assert get_json(client, URL, sleep=sleeps.append) == {"ok": True}
    assert route.call_count == 3
    assert sleeps == [2, 4]


@respx.mock
def test_retry_after_header_is_honoured():
    respx.get(URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(200, json={}),
        ]
    )
    sleeps: list[float] = []
    with httpx.Client() as client:
        get_json(client, URL, sleep=sleeps.append)
    assert sleeps == [7]


@respx.mock
def test_retries_transport_errors():
    respx.get(URL).mock(
        side_effect=[httpx.ConnectError("boom"), httpx.Response(200, json={"a": 1})]
    )
    sleeps: list[float] = []
    with httpx.Client() as client:
        assert get_json(client, URL, sleep=sleeps.append) == {"a": 1}
    assert sleeps == [2]


@respx.mock
def test_404_raises_without_retry():
    route = respx.get(URL).mock(return_value=httpx.Response(404))
    sleeps: list[float] = []
    with httpx.Client() as client, pytest.raises(httpx.HTTPStatusError) as exc:
        get_json(client, URL, sleep=sleeps.append)
    assert exc.value.response.status_code == 404
    assert route.call_count == 1
    assert sleeps == []


@respx.mock
def test_exhausted_attempts_raise_transient_error():
    route = respx.get(URL).mock(return_value=httpx.Response(503))
    with httpx.Client() as client, pytest.raises(TransientHTTPError):
        get_json(client, URL, sleep=lambda _s: None)
    assert route.call_count == 6


@respx.mock
def test_backoff_is_capped_at_sixty_seconds():
    respx.get(URL).mock(return_value=httpx.Response(503))
    sleeps: list[float] = []
    with httpx.Client() as client, pytest.raises(TransientHTTPError):
        get_json(client, URL, max_attempts=8, sleep=sleeps.append)
    assert max(sleeps) == 60


@respx.mock
def test_retry_after_at_max_backoff_is_still_retried():
    respx.get(URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": str(MAX_BACKOFF_SECONDS)}),
            httpx.Response(200, json={}),
        ]
    )
    sleeps: list[float] = []
    with httpx.Client() as client:
        get_json(client, URL, sleep=sleeps.append)
    assert sleeps == [MAX_BACKOFF_SECONDS]


@respx.mock
def test_retry_after_beyond_max_backoff_fails_fast():
    route = respx.get(URL).mock(return_value=httpx.Response(429, headers={"Retry-After": "57724"}))
    sleeps: list[float] = []
    with httpx.Client() as client, pytest.raises(TransientHTTPError, match="57724"):
        request_with_retry(client, "GET", URL, sleep=sleeps.append)
    assert route.call_count == 1
    assert sleeps == []


@respx.mock
def test_request_with_retry_retries_503_then_ok():
    respx.get(URL).mock(side_effect=[httpx.Response(503), httpx.Response(200, text="hi")])
    sleeps: list[float] = []
    with httpx.Client() as client:
        r = request_with_retry(client, "GET", URL, sleep=sleeps.append)
    assert r.status_code == 200
    assert len(sleeps) == 1


@respx.mock
def test_request_with_retry_returns_404_without_raising():
    route = respx.get(URL).mock(return_value=httpx.Response(404))
    with httpx.Client() as client:
        assert request_with_retry(client, "GET", URL, sleep=lambda s: None).status_code == 404
    assert route.call_count == 1


@respx.mock
def test_request_with_retry_custom_retry_statuses():
    route = respx.get(URL).mock(return_value=httpx.Response(500))
    with httpx.Client() as client:
        r = request_with_retry(client, "GET", URL, retry_statuses={503}, sleep=lambda s: None)
    assert r.status_code == 500
    assert route.call_count == 1


@respx.mock
def test_request_with_retry_raises_when_exhausted():
    respx.get(URL).mock(return_value=httpx.Response(503))
    with httpx.Client() as client, pytest.raises(TransientHTTPError):
        request_with_retry(client, "GET", URL, max_attempts=2, sleep=lambda s: None)


def test_build_client_user_agent_includes_mailto_when_set():
    client = build_client(mailto="ops@example.org")
    assert client.headers["User-Agent"] == (
        f"forrt-notify/{__version__} "
        "(+https://github.com/forrtproject/forrt-notify; mailto:ops@example.org)"
    )


def test_build_client_user_agent_has_no_mailto_by_default():
    assert "mailto" not in build_client().headers["User-Agent"]
    assert "mailto" not in build_client(mailto=None).headers["User-Agent"]
