from typing import Protocol, runtime_checkable

from forrt_notify.models.schemas import ExtractedReference, Finding, SourceDocument


@runtime_checkable
class CheckModule(Protocol):
    name: str

    def refresh_reference_data(self) -> None: ...
    def check(self, doc: SourceDocument, refs: list[ExtractedReference]) -> list[Finding]: ...
