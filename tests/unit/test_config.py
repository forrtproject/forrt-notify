from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from forrt_notify.config import GatingSettings, load_settings

DEFAULT_TOML = Path(__file__).resolve().parents[2] / "config" / "default.toml"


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


def test_dotenv_is_loaded(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("OSF__API_TOKEN=abc\nDATABASE_URL=sqlite:///env.db\n")
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / ".env"))
    s = load_settings(tmp_path / "missing.toml")
    assert s.osf.api_token is not None
    assert s.osf.api_token.get_secret_value() == "abc"
    assert s.database_url == "sqlite:///env.db"


def test_real_env_overrides_dotenv(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("DATABASE_URL=sqlite:///env.db\n")
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / ".env"))
    monkeypatch.setenv("DATABASE_URL", "sqlite:///real.db")
    assert load_settings(tmp_path / "missing.toml").database_url == "sqlite:///real.db"


def test_dotenv_overrides_toml(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("OSF__PAGE_SIZE=5\n")
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / ".env"))
    p = tmp_path / "c.toml"
    p.write_text("[osf]\npage_size = 7\n")
    assert load_settings(p).osf.page_size == 5


def test_missing_dotenv_still_loads_toml(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[osf]\npage_size = 7\n")
    assert load_settings(p).osf.page_size == 7


def test_dotenv_unrelated_keys_are_ignored(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("FOO=1\nOSF__API_TOKEN=abc\n")
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / ".env"))
    s = load_settings(tmp_path / "missing.toml")
    assert s.osf.api_token is not None
    assert s.osf.api_token.get_secret_value() == "abc"


def test_env_file_path_from_env(tmp_path, monkeypatch):
    other = tmp_path / "other.env"
    other.write_text("OSF__PAGE_SIZE=9\n")
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(other))
    assert load_settings(tmp_path / "missing.toml").osf.page_size == 9


def test_parsing_defaults(tmp_path):
    assert load_settings(tmp_path / "missing.toml").parsing.min_pdf_words == 1000


def test_parsing_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("PARSING__MAX_FILE_MB", "7")
    assert load_settings(tmp_path / "missing.toml").parsing.max_file_mb == 7


def test_enrichment_defaults_and_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / "none.env"))
    monkeypatch.delenv("ENRICHMENT__MAILTO", raising=False)
    monkeypatch.delenv("ENRICHMENT__OPENALEX_API_KEY", raising=False)
    s = load_settings(tmp_path / "missing.toml").enrichment
    assert s.mailto == ""
    assert s.openalex_api_key == ""
    assert s.crossref_threshold == 78
    assert s.citation_style == "apa"
    monkeypatch.setenv("ENRICHMENT__MAILTO", "a@b.org")
    assert load_settings(tmp_path / "missing.toml").enrichment.mailto == "a@b.org"


def test_default_toml_has_enrichment_without_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / "none.env"))
    s = load_settings(DEFAULT_TOML).enrichment
    assert s.request_delay_seconds == 0.2
    assert s.mailto == ""
    assert s.openalex_api_key == ""


def test_gating_defaults_from_default_toml(monkeypatch, tmp_path):
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / "none.env"))
    g = load_settings(DEFAULT_TOML).gating
    assert (g.auto_pass_max, g.review_max, g.review_ttl_days, g.mixed_hold_hours) == (
        0.22,
        0.35,
        14,
        48,
    )


def test_gating_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / "none.env"))
    monkeypatch.setenv("GATING__AUTO_PASS_MAX", "0.29")
    assert load_settings(DEFAULT_TOML).gating.auto_pass_max == 0.29


def test_gating_rejects_auto_pass_above_review():
    with pytest.raises(ValidationError):
        GatingSettings(auto_pass_max=0.4, review_max=0.35)


@pytest.mark.parametrize(
    "field, value",
    [
        ("auto_pass_max", -0.1),
        ("review_max", -0.1),
        ("review_ttl_days", 0),
        ("review_ttl_days", -1),
        ("mixed_hold_hours", -1),
    ],
)
def test_gating_rejects_out_of_range_values(field, value):
    with pytest.raises(ValidationError):
        GatingSettings(**{field: value})


def test_gating_accepts_zero_hold_and_zero_bands():
    s = GatingSettings(auto_pass_max=0, review_max=0, mixed_hold_hours=0)
    assert s.mixed_hold_hours == 0


def test_delivery_and_notification_defaults(tmp_path):
    s = load_settings(tmp_path / "missing.toml")
    assert s.delivery.sink == "dry_run"
    assert s.delivery.outbox_dir == "data/outbox"
    assert s.delivery.recipient_policy == "none"
    assert s.delivery.max_attempts == 3
    assert s.delivery.live_sending_enabled is False
    assert s.notification.greeting == "Dear Author,"
    assert s.notification.feedback_base_url == ""
    assert s.notification.unsubscribe_url == ""
    assert s.notification.privacy_url == "https://forrt.org/marco/privacy"
    assert s.notification.project_url == "https://forrt.org/marco"


def test_delivery_sink_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("DELIVERY__SINK", "json_file")
    assert load_settings(tmp_path / "missing.toml").delivery.sink == "json_file"


def test_default_toml_matches_delivery_defaults():
    from forrt_notify.config import DeliverySettings, NotificationSettings

    s = load_settings(DEFAULT_TOML)
    assert s.delivery == DeliverySettings()
    assert s.notification == NotificationSettings()


def test_live_sending_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("DELIVERY__LIVE_SENDING_ENABLED", "true")
    assert load_settings(tmp_path / "missing.toml").delivery.live_sending_enabled is True


def test_pipeline_lease_ttl_default_and_toml(monkeypatch, tmp_path):
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / "none.env"))
    assert load_settings(tmp_path / "missing.toml").pipeline.lease_ttl_minutes == 180
    assert load_settings(DEFAULT_TOML).pipeline.lease_ttl_minutes == 180


def test_pipeline_lease_ttl_must_exceed_budget_margin():
    from pydantic import ValidationError

    from forrt_notify.config import PipelineSettings

    with pytest.raises(ValidationError):
        PipelineSettings(lease_ttl_minutes=30)
