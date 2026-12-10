from types import SimpleNamespace

import pytest

from forrt_notify import checks
from forrt_notify.checks.base import CheckModule
from forrt_notify.config import load_settings


class FakeCheck:
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def refresh_reference_data(self) -> None: ...
    def check(self, doc, refs):
        return []


def _fake_entry_point(name):
    cls = type(f"Fake_{name}", (FakeCheck,), {"name": name})
    return SimpleNamespace(name=name, load=lambda: cls)


@pytest.fixture
def fake_eps(monkeypatch):
    eps = [_fake_entry_point(n) for n in ("alpha", "beta", "gamma")]
    monkeypatch.setattr(checks, "entry_points", lambda group: eps)


@pytest.fixture
def no_env_file(monkeypatch, tmp_path):
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / "missing.env"))


def test_load_check_passes_kwargs(fake_eps):
    module = checks.load_check("alpha", x=1)
    assert isinstance(module, CheckModule)
    assert module.kwargs == {"x": 1}


def test_unknown_check_lists_available_names(fake_eps):
    with pytest.raises(KeyError, match="alpha, beta, gamma"):
        checks.load_check("nope")


def test_enabled_checks_keeps_config_order(fake_eps, no_env_file, tmp_path, monkeypatch):
    monkeypatch.setenv("CHECKS__ENABLED", '["gamma", "alpha"]')
    settings = load_settings(tmp_path / "missing.toml")
    modules = checks.enabled_checks(settings, client="c")
    assert [c.name for c in modules] == ["gamma", "alpha"]
    assert all(m.kwargs == {"settings": settings, "client": "c"} for m in modules)


def test_empty_enabled_gives_no_checks(fake_eps, no_env_file, tmp_path, monkeypatch):
    monkeypatch.setenv("CHECKS__ENABLED", "[]")
    assert checks.enabled_checks(load_settings(tmp_path / "missing.toml")) == []


def test_check_settings_defaults(no_env_file, tmp_path):
    s = load_settings(tmp_path / "missing.toml")
    assert s.checks.enabled == ["flora_replications", "retractions"]
    assert s.flora.csv_path == "data/flora/flora_filtered.csv"
    assert s.flora.csv_ttl_hours == 48
    assert s.flora.replications_only is False
    assert s.flora.title_guard_ratio == 90
    assert s.flora.atlas_url == "https://forrt.org/flora-replication-atlas/"


def test_flora_replications_only_env_override(no_env_file, tmp_path, monkeypatch):
    monkeypatch.setenv("FLORA__REPLICATIONS_ONLY", "true")
    assert load_settings(tmp_path / "missing.toml").flora.replications_only is True
