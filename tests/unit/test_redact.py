import pytest

from forrt_notify.redact import redact, redact_secrets


@pytest.mark.parametrize("name", ["api_key", "key", "token", "access_token", "mailto"])
def test_masks_query_param_values(name):
    out = redact(f"GET https://x.org/w?a=1&{name}=SECRET&b=2 failed")
    assert "SECRET" not in out
    assert f"{name}=***" in out
    assert "a=1" in out
    assert "b=2" in out


def test_does_not_mask_longer_names():
    assert redact("monkey=banana") == "monkey=banana"


def test_masks_bearer_tokens():
    assert redact("Authorization: Bearer abc.DEF-123 rejected") == (
        "Authorization: Bearer *** rejected"
    )


def test_masks_email_addresses():
    out = redact("contact someone.name+x@example.org for access")
    assert "example.org" not in out
    assert out == "contact *** for access"


def test_collapses_whitespace():
    assert redact("a \n\t b   c") == "a b c"


def test_truncates_to_limit():
    assert redact("x" * 600) == "x" * 500
    assert redact("abcdef", limit=3) == "abc"


def test_combined_openalex_url():
    raw = (
        "Client error '429 Too Many Requests' for url "
        "'https://api.openalex.org/works?filter=doi:10.1/x&api_key=SECRET&mailto=me@lab.org'\n"
        "Authorization: Bearer TOKEN123"
    )
    out = redact(raw)
    for leaked in ("SECRET", "me@lab.org", "TOKEN123"):
        assert leaked not in out
    assert "429 Too Many Requests" in out
    assert "filter=doi:10.1/x" in out


def test_masks_percent_encoded_email():
    out = redact("send?to=jane%40uni.edu&x=1")
    assert "uni.edu" not in out
    assert "x=1" in out


def test_masks_url_userinfo():
    out = redact("postgresql://user:s3cr%40t!x@localhost/db and https://u:p@host.org/a")
    assert "s3cr" not in out
    assert "u:p" not in out
    assert "localhost/db" in out


@pytest.mark.parametrize(
    "name", ["secret", "password", "sig", "signature", "auth", "apikey", "api-key"]
)
@pytest.mark.parametrize("casing", [str.lower, str.upper])
def test_masks_more_param_names(name, casing):
    out = redact(f"GET https://x.org/w?a=1&{casing(name)}=hunter2&b=2")
    assert "hunter2" not in out
    assert "a=1" in out
    assert "b=2" in out


def test_masks_percent_encoded_param_names():
    assert "SECRET" not in redact("https://x.org/w?api%5Fkey=SECRET&b=2")
    assert "SECRET" not in redact("https://x.org/w?API%2Dkey=SECRET&b=2")


def test_redact_secrets_keeps_newlines_and_length():
    text = "line one\n  api_key=S token=T\nend " + "x" * 600
    out = redact_secrets(text)
    assert out.count("\n") == 2
    assert "S " not in out and "api_key=***" in out
    assert len(out) > 500
