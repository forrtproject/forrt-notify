import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

JSONType = sa.JSON().with_variant(JSONB, "postgresql")


class UTCDateTime(sa.TypeDecorator[datetime]):
    impl = sa.DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: sa.Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: sa.Dialect) -> datetime | None:
        # SQLite drops tzinfo on read
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(sa.String(64))
    source_id: Mapped[str] = mapped_column(sa.String(255), unique=True)
    work_family_id: Mapped[str] = mapped_column(sa.String(255), index=True)
    version: Mapped[int | None] = mapped_column(default=None)
    work_type: Mapped[str] = mapped_column(sa.String(32))
    provider: Mapped[str | None] = mapped_column(sa.String(64), default=None)
    doi: Mapped[str | None] = mapped_column(sa.String(255), default=None)
    title: Mapped[str] = mapped_column(sa.Text)
    landing_url: Mapped[str] = mapped_column(sa.Text)
    file_url: Mapped[str | None] = mapped_column(sa.Text, default=None)
    file_mime: Mapped[str | None] = mapped_column(sa.String(128), default=None)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(sa.String(32), default="ingested")
    published_at: Mapped[datetime] = mapped_column(UTCDateTime)
    ingested_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow)


class DocumentError(Base):
    __tablename__ = "document_errors"

    document_id: Mapped[int] = mapped_column(
        sa.ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    stage: Mapped[str] = mapped_column(sa.String(16))
    reason: Mapped[str] = mapped_column(sa.String(64))
    attempts: Mapped[int]
    last_at: Mapped[datetime] = mapped_column(UTCDateTime)
    message: Mapped[str | None] = mapped_column(sa.Text, nullable=True)


class DoiLookupCache(Base):
    __tablename__ = "doi_lookup_cache"

    source: Mapped[str] = mapped_column(sa.String(16), primary_key=True)
    query_key: Mapped[str] = mapped_column(sa.CHAR(64), primary_key=True)
    doi: Mapped[str | None] = mapped_column(sa.String(255), nullable=True, default=None)
    looked_up_at: Mapped[datetime] = mapped_column(UTCDateTime)


class CitationCache(Base):
    __tablename__ = "citation_cache"

    doi: Mapped[str] = mapped_column(sa.String(255), primary_key=True)
    style: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    citation: Mapped[str | None] = mapped_column(sa.Text, nullable=True, default=None)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)


class DocumentRelatedDoi(Base):
    __tablename__ = "document_related_dois"

    document_id: Mapped[int] = mapped_column(
        sa.ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    doi: Mapped[str] = mapped_column(sa.String(255), primary_key=True, index=True)


class DocumentArtifact(Base):
    __tablename__ = "document_artifacts"
    __table_args__ = (
        sa.UniqueConstraint(
            "document_id", "file_sha256", name="uq_document_artifacts_document_sha"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(sa.ForeignKey("documents.id"), index=True)
    file_sha256: Mapped[str | None] = mapped_column(sa.String(64), default=None)
    tei_ref: Mapped[str | None] = mapped_column(sa.Text, default=None)
    parsed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)


class Reference(Base):
    __tablename__ = "references"
    __table_args__ = (
        sa.UniqueConstraint("document_id", "ref_index", name="uq_references_document_ref_index"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(sa.ForeignKey("documents.id"), index=True)
    ref_index: Mapped[int]
    raw_citation: Mapped[str] = mapped_column(sa.Text)
    doi: Mapped[str | None] = mapped_column(sa.String(255), default=None)
    doi_source: Mapped[str | None] = mapped_column(sa.String(64), default=None)
    match_distance: Mapped[float | None] = mapped_column(default=None)


class FindingRow(Base):
    __tablename__ = "findings"
    __table_args__ = (
        sa.CheckConstraint(
            "(reference_id IS NOT NULL AND document_id IS NULL AND original_doi IS NULL) OR "
            "(reference_id IS NULL AND document_id IS NOT NULL AND original_doi IS NOT NULL)",
            name="ck_findings_reference_xor_document",
        ),
        sa.CheckConstraint(
            "gate_status IN ('ungated','auto_pass','rejected')",
            name="ck_findings_gate_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("documents.id"), index=True, default=None
    )
    reference_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("references.id"), index=True, default=None
    )
    check_module: Mapped[str] = mapped_column(sa.String(64))
    category: Mapped[str] = mapped_column(sa.String(64))
    original_doi: Mapped[str | None] = mapped_column(sa.String(255), default=None)
    evidence_doi: Mapped[str | None] = mapped_column(sa.String(255), default=None)
    confidence: Mapped[str] = mapped_column(sa.String(16))
    gate_status: Mapped[str] = mapped_column(sa.String(32), index=True, default="ungated")
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    gated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(sa.ForeignKey("documents.id"), index=True)
    recipient_policy: Mapped[str] = mapped_column(sa.String(64))
    status: Mapped[str] = mapped_column(sa.String(16))
    provider_msg_id: Mapped[str | None] = mapped_column(sa.String(255), default=None)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)


class NotificationFinding(Base):
    __tablename__ = "notification_findings"

    notification_id: Mapped[int] = mapped_column(
        sa.ForeignKey("notifications.id", ondelete="CASCADE"), primary_key=True
    )
    finding_id: Mapped[int] = mapped_column(
        sa.ForeignKey("findings.id"), primary_key=True, index=True
    )


class SentFamily(Base):
    __tablename__ = "sent_families"

    work_family_id: Mapped[str] = mapped_column(sa.String(255), primary_key=True)
    notification_id: Mapped[int] = mapped_column(sa.ForeignKey("notifications.id"))

    __table_args__ = (
        sa.UniqueConstraint("notification_id", name="uq_sent_families_notification_id"),
    )


class PipelineRun(Base):
    __tablename__ = "pipeline_runs"
    __table_args__ = (
        sa.Index(
            "uq_pipeline_runs_active_lease",
            "stage",
            unique=True,
            sqlite_where=sa.text("stage = 'lease' AND finished_at IS NULL"),
            postgresql_where=sa.text("stage = 'lease' AND finished_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    stage: Mapped[str] = mapped_column(sa.String(64))
    source: Mapped[str | None] = mapped_column(sa.String(64), default=None)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)
    items_processed: Mapped[int] = mapped_column(default=0)
    errors_count: Mapped[int] = mapped_column(default=0)
    meta_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)


class RunActivity(Base):
    __tablename__ = "run_activity"

    run_pk: Mapped[int] = mapped_column(
        sa.ForeignKey("pipeline_runs.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("documents.id", ondelete="SET NULL"), default=None
    )
    step: Mapped[str] = mapped_column(sa.String(32))
    detail: Mapped[str | None] = mapped_column(sa.Text, default=None)
    position: Mapped[int | None] = mapped_column(default=None)
    total: Mapped[int | None] = mapped_column(default=None)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class SyncState(Base):
    __tablename__ = "sync_state"

    source: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    cursor_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_utcnow, onupdate=_utcnow)


def make_engine(url: str) -> Engine:
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite" and parsed.database not in (None, "", ":memory:"):
        assert parsed.database is not None
        Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url)
    if parsed.get_backend_name() == "sqlite":

        @event.listens_for(engine, "connect")
        def _enable_foreign_keys(dbapi_conn: Any, _record: Any) -> None:
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)


def make_readonly_engine(url: str) -> Engine:
    parsed = make_url(url)
    if parsed.get_backend_name() != "sqlite":
        return create_engine(url, execution_options={"postgresql_readonly": True})
    if parsed.database in (None, "", ":memory:"):
        raise ValueError("The dashboard needs a database file, not an in-memory database")
    path = Path(parsed.database).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Database not found: {path}")
    return create_engine(
        "sqlite://", creator=lambda: sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    )


def database_label(url: str) -> str:
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite":
        return parsed.database or ""
    return f"{parsed.get_backend_name()}://{parsed.host or 'localhost'}/{parsed.database or ''}"
