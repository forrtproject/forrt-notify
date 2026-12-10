from importlib.metadata import entry_points
from typing import Any

from forrt_notify.sources.base import SourceAdapter

ENTRY_POINT_GROUP = "forrt_notify.sources"


def _available() -> dict[str, Any]:
    return {ep.name: ep for ep in entry_points(group=ENTRY_POINT_GROUP)}


def require_source(name: str) -> None:
    available = _available()
    if name not in available:
        raise KeyError(f"unknown source {name!r}; available: {', '.join(sorted(available))}")


def load_source(name: str, **kwargs: Any) -> SourceAdapter:
    require_source(name)
    available = _available()
    adapter: SourceAdapter = available[name].load()(**kwargs)
    return adapter
