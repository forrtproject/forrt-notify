from datetime import datetime
from typing import Protocol, runtime_checkable

from forrt_notify.models.schemas import SourceDocument


@runtime_checkable
class SourceAdapter(Protocol):
    name: str

    def fetch_since(self, since: datetime, *, limit: int) -> list[SourceDocument]: ...
    def fetch_one(self, identifier: str) -> SourceDocument | None: ...
