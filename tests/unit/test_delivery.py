import json

import pytest

from forrt_notify.config import Settings
from forrt_notify.delivery.base import LiveSendingDisabled, load_sink
from forrt_notify.delivery.sinks import DryRunSink, JsonFileSink
from forrt_notify.models.schemas import (
    DeliveryResult,
    DeliveryStatus,
    Finding,
    FindingCategory,
    RenderedNotification,
    WorkType,
)


def _payload(source_id: str = "abc/x_v1") -> RenderedNotification:
    return RenderedNotification(
        source="osf_preprints",
        source_id=source_id,
        work_family_id="abc",
        work_type=WorkType.PREPRINT,
        landing_url="https://osf.io/abc",
        subject="A retraction notice related to a citation in your preprint",
        body_markdown="# md",
        body_html="<h1>html</h1>",
        body_text="text ünï",
        findings=[
            Finding(
                check_module="retractions",
                category=FindingCategory.CITED_RETRACTION,
                original_doi="10.1/x",
                original_citation="Cite",
                summary="s",
                confidence="high",
            )
        ],
    )


def test_rendered_notification_json_roundtrip():
    p = _payload()
    assert RenderedNotification.model_validate(json.loads(p.model_dump_json())) == p


def test_dry_run_sink_returns_dry_run():
    result = DryRunSink().send(_payload())
    assert result == DeliveryResult(status=DeliveryStatus.DRY_RUN)


def test_json_file_sink_writes_three_files(tmp_path):
    out = tmp_path / "nested" / "outbox"
    result = JsonFileSink(out).send(_payload())
    assert result.status == DeliveryStatus.DRY_RUN
    data = json.loads((out / "abc_x_v1.json").read_text(encoding="utf-8"))
    assert data["subject"].startswith("A retraction notice")
    assert (out / "abc_x_v1.html").read_text(encoding="utf-8") == "<h1>html</h1>"
    assert (out / "abc_x_v1.txt").read_text(encoding="utf-8") == "text ünï"


def test_safe_sinks_load_without_flag(tmp_path):
    settings = Settings(delivery={"outbox_dir": str(tmp_path)})
    assert settings.delivery.live_sending_enabled is False
    assert isinstance(load_sink("dry_run", settings), DryRunSink)
    assert isinstance(load_sink("json_file", settings), JsonFileSink)


def test_other_sink_refused_by_default(tmp_path):
    settings = Settings(delivery={"outbox_dir": str(tmp_path)})
    with pytest.raises(LiveSendingDisabled, match="sink smtp"):
        load_sink("smtp", settings)


def test_other_sink_allowed_when_enabled_then_unknown(tmp_path):
    settings = Settings(delivery={"outbox_dir": str(tmp_path), "live_sending_enabled": True})
    with pytest.raises(KeyError, match="unknown sink: nope"):
        load_sink("nope", settings)


def test_safe_sink_names_are_never_resolved_through_entry_points(monkeypatch):
    class Shadow:
        def __init__(self, name):
            self.name = name

        def load(self):
            raise AssertionError("entry point must not be loaded")

    monkeypatch.setattr(
        "forrt_notify.delivery.base.entry_points",
        lambda group: [Shadow("dry_run"), Shadow("json_file")],
    )
    assert type(load_sink("dry_run", Settings())) is DryRunSink
    assert type(load_sink("json_file", Settings())) is JsonFileSink
