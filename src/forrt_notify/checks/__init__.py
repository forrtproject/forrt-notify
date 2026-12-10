from importlib.metadata import entry_points
from typing import Any

from forrt_notify.checks.base import CheckModule
from forrt_notify.config import Settings

ENTRY_POINT_GROUP = "forrt_notify.checks"


def load_check(name: str, **kwargs: Any) -> CheckModule:
    available = {ep.name: ep for ep in entry_points(group=ENTRY_POINT_GROUP)}
    if name not in available:
        raise KeyError(f"unknown check {name!r}; available: {', '.join(sorted(available))}")
    module: CheckModule = available[name].load()(**kwargs)
    return module


def enabled_checks(settings: Settings, **kwargs: Any) -> list[CheckModule]:
    return [load_check(name, settings=settings, **kwargs) for name in settings.checks.enabled]
