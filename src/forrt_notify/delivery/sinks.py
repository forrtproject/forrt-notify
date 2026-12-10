import re
from pathlib import Path

from forrt_notify.config import Settings
from forrt_notify.logging import get_logger
from forrt_notify.models.schemas import DeliveryResult, DeliveryStatus, RenderedNotification

log = get_logger(module="delivery")

_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]")


class DryRunSink:
    def __init__(self, name: str = "dry_run") -> None:
        self.name = name

    def send(self, payload: RenderedNotification) -> DeliveryResult:
        log.info(
            "dry_run_notification",
            source_id=payload.source_id,
            subject=payload.subject,
            findings=len(payload.findings),
        )
        return DeliveryResult(status=DeliveryStatus.DRY_RUN)


class JsonFileSink:
    def __init__(self, outbox_dir: Path, name: str = "json_file") -> None:
        self.outbox_dir = outbox_dir
        self.name = name

    def send(self, payload: RenderedNotification) -> DeliveryResult:
        self.outbox_dir.mkdir(parents=True, exist_ok=True)
        stem = _UNSAFE.sub("_", payload.source_id)
        json_text = payload.model_dump_json(indent=2)
        (self.outbox_dir / f"{stem}.json").write_text(json_text, encoding="utf-8")
        (self.outbox_dir / f"{stem}.html").write_text(payload.body_html, encoding="utf-8")
        (self.outbox_dir / f"{stem}.txt").write_text(payload.body_text, encoding="utf-8")
        log.info("outbox_written", source_id=payload.source_id, path=str(self.outbox_dir))
        return DeliveryResult(status=DeliveryStatus.DRY_RUN)


def dry_run_from_settings(settings: Settings) -> DryRunSink:
    return DryRunSink()


def json_file_from_settings(settings: Settings) -> JsonFileSink:
    return JsonFileSink(Path(settings.delivery.outbox_dir))
