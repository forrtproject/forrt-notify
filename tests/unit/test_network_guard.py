import httpx
import pytest


def test_live_requests_are_blocked() -> None:
    with pytest.raises((RuntimeError, httpx.ConnectError), match="live network blocked"):
        httpx.get("https://rep-api.forrt.org/v1/original-lookup?dois=10.1/x", timeout=2)


def test_localhost_is_still_allowed() -> None:
    with pytest.raises(httpx.ConnectError) as info:
        httpx.get("http://127.0.0.1:9/", timeout=2)
    assert "live network blocked" not in str(info.value)
