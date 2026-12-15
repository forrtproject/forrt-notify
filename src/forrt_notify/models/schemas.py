from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class WorkType(StrEnum):
    PREPRINT = "preprint"
    STAGE1_RR = "stage1_rr"
    PREREGISTRATION = "preregistration"


class RetiredStatus(StrEnum):
    WITHDRAWN = "withdrawn"
    OLD_VERSION = "old_version"


class SourceDocument(BaseModel):
    source: str
    source_id: str
    work_family_id: str
    version: int | None = None
    work_type: WorkType
    provider: str | None = None
    title: str
    doi: str | None = None
    related_dois: list[str] = Field(default_factory=list)
    landing_url: str
    file_url: str | None = None
    file_mime: str | None = None
    published_at: datetime
    retired_as: RetiredStatus | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ExtractedReference(BaseModel):
    ref_index: int
    raw_citation: str
    doi: str | None = None
    doi_source: str | None = None
    match_distance: float | None = None
    title: str | None = None
    authors: list[str] = Field(default_factory=list)
    year: int | None = None


class FindingCategory(StrEnum):
    UNCITED_REPLICATION = "uncited_replication"
    CITED_RETRACTION = "cited_retraction"
    CITED_EXPRESSION_OF_CONCERN = "cited_expression_of_concern"


class Finding(BaseModel):
    check_module: str
    category: FindingCategory
    original_doi: str
    original_citation: str
    evidence_doi: str | None = None
    evidence_url: str | None = None
    summary: str
    confidence: str  # "high" | "borderline" | "low"
    match_distance: float | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class DeliveryStatus(StrEnum):
    DRY_RUN = "dry_run"
    SENT = "sent"
    SUPPRESSED = "suppressed"
    FAILED = "failed"


class RenderedNotification(BaseModel):
    source: str
    source_id: str
    work_family_id: str
    work_type: WorkType
    landing_url: str
    subject: str
    body_markdown: str
    body_html: str
    body_text: str
    findings: list[Finding]


class DeliveryResult(BaseModel):
    status: DeliveryStatus
    provider_msg_id: str | None = None
    detail: str | None = None
