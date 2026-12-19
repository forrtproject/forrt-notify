from contextlib import AbstractContextManager
from importlib.metadata import entry_points
from typing import Any

from forrt_notify.config import Settings
from forrt_notify.sources.base import SourceAdapter

ENTRY_POINT_GROUP = "forrt_notify.sources"


def _available() -> dict[str, Any]:
    return {ep.name: ep for ep in entry_points(group=ENTRY_POINT_GROUP)}


def require_source(name: str) -> None:
    available = _available()
    if name not in available:
        raise KeyError(f"unknown source {name!r}; available: {', '.join(sorted(available))}")


def open_source(name: str, settings: Settings) -> AbstractContextManager[SourceAdapter]:
    """Open an adapter with its own HTTP client, so credentials stay with their source."""
    require_source(name)
    connection: AbstractContextManager[SourceAdapter] = _available()[name].load().connect(settings)
    return connection
