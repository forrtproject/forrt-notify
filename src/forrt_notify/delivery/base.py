from importlib.metadata import entry_points
from pathlib import Path
from typing import Protocol

from forrt_notify.config import Settings
from forrt_notify.models.schemas import DeliveryResult, RenderedNotification, SourceDocument

ENTRY_POINT_GROUP = "forrt_notify.delivery"


class DeliveryAborted(Exception):
    """Raised by a sink, before sending, to stop the run; the paper stays queued."""


class LiveSendingDisabled(Exception):
    """Raised when a sink other than the built-in safe ones is requested without the flag."""


class NotificationSink(Protocol):
    """`sent` sinks must add an unsubscribe link; core never logs exception text or `detail`."""

    name: str

    def send(self, payload: RenderedNotification) -> DeliveryResult: ...


class RecipientResolver(Protocol):
    name: str

    def resolve(self, doc: SourceDocument) -> list[str]: ...


class SuppressionChecker(Protocol):
    name: str

    def is_suppressed(self, email: str) -> bool: ...


def load_sink(name: str, settings: Settings) -> NotificationSink:
    from forrt_notify.delivery.sinks import DryRunSink, JsonFileSink

    if name == "dry_run":
        return DryRunSink()
    if name == "json_file":
        return JsonFileSink(Path(settings.delivery.outbox_dir))
    if not settings.delivery.live_sending_enabled:
        raise LiveSendingDisabled(
            f"live sending is disabled; set DELIVERY__LIVE_SENDING_ENABLED=true to use sink {name}"
        )
    available = {ep.name: ep for ep in entry_points(group=ENTRY_POINT_GROUP)}
    if name not in available:
        raise KeyError(f"unknown sink: {name}")
    sink: NotificationSink = available[name].load()(settings)
    return sink
