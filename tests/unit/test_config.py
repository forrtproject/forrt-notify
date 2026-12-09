from datetime import date

from forrt_notify.config import load_settings


def test_defaults_match_spec(tmp_path):
    s = load_settings(tmp_path / "missing.toml")
    assert s.database_url == "sqlite:///./data/notify.db"
    assert s.ingest.excluded_providers == ["thesiscommons"]
    assert s.ingest.start_date == date(2026, 9, 17)


def test_toml_overrides_defaults(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[ingest]\nexcluded_providers = ["a", "b"]\n')
    assert load_settings(p).ingest.excluded_providers == ["a", "b"]


def test_env_overrides_toml(tmp_path, monkeypatch):
    p = tmp_path / "c.toml"
    p.write_text('[ingest]\nstart_date = "2026-10-01"\n')
    monkeypatch.setenv("INGEST__START_DATE", "2026-11-01")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///x.db")
    s = load_settings(p)
    assert s.ingest.start_date == date(2026, 11, 1)
    assert s.database_url == "sqlite:///x.db"


def test_api_token_never_printed(monkeypatch, tmp_path):
    monkeypatch.setenv("OSF__API_TOKEN", "secret-token")
    s = load_settings(tmp_path / "m.toml")
    assert "secret-token" not in repr(s)
    assert s.osf.api_token is not None
    assert s.osf.api_token.get_secret_value() == "secret-token"


def test_config_path_from_env(tmp_path, monkeypatch):
    p = tmp_path / "c.toml"
    p.write_text("[osf]\npage_size = 7\n")
    monkeypatch.setenv("FORRT_NOTIFY_CONFIG", str(p))
    assert load_settings().osf.page_size == 7


def test_grobid_url_unprefixed(tmp_path, monkeypatch):
    monkeypatch.setenv("GROBID_URL", "http://g:1")
    assert load_settings(tmp_path / "m.toml").grobid_url == "http://g:1"
