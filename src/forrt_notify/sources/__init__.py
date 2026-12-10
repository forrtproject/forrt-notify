from importlib.metadata import entry_points
from typing import Any

from forrt_notify.sources.base import SourceAdapter

ENTRY_POINT_GROUP = "forrt_notify.sources"


def load_source(name: str, **kwargs: Any) -> SourceAdapter:
    available = {ep.name: ep for ep in entry_points(group=ENTRY_POINT_GROUP)}
    if name not in available:
        raise KeyError(f"unknown source {name!r}; available: {', '.join(sorted(available))}")
    adapter: SourceAdapter = available[name].load()(**kwargs)
    return adapter
