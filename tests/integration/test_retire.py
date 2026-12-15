from datetime import UTC, datetime

import pytest

from forrt_notify.models.db import Document
from forrt_notify.models.repositories import DocumentRepo, ErrorRepo
from forrt_notify.models.schemas import RetiredStatus, SourceDocument, WorkType
from forrt_notify.pipeline.retire import retire, retire_older_versions
from forrt_notify.pipeline.retry import RetryError, requeue

NOW = datetime(2026, 11, 1, tzinfo=UTC)


def make_doc(family: str, version: int) -> SourceDocument:
    return SourceDocument(
        source="fake",
        source_id=f"{family}_v{version}",
        work_family_id=family,
        version=version,
        work_type=WorkType.PREPRINT,
        title="t",
        landing_url="https://example.org",
        published_at=NOW,
    )


def store(session, doc, status="parsed"):
    repo = DocumentRepo(session)
    document_id, _ = repo.upsert(doc)
    repo.set_status(document_id, status)
    ErrorRepo(session).record(document_id, "enrich", "ReadTimeout", NOW)
    return document_id


@pytest.mark.parametrize(
    "status",
    [
        "ingested",
        "parsed",
        "enriched",
        "checked",
        "gated",
        "skipped",
        "unsupported",
        "delivery_failed",
    ],
)
def test_unfinished_paper_is_retired_for_good(session_factory, status):
    with session_factory.begin() as s:
        document_id = store(s, make_doc("a", 1), status)
        retire(s, make_doc("a", 1), RetiredStatus.WITHDRAWN)
        assert DocumentRepo(s).status(document_id) == "withdrawn"
        assert ErrorRepo(s).get(document_id) is None
        with pytest.raises(RetryError):
            requeue(s, document_id)


@pytest.mark.parametrize("status", ["delivering", "notified", "nothing_to_send", "old_version"])
def test_finished_paper_keeps_its_status(session_factory, status):
    with session_factory.begin() as s:
        document_id = store(s, make_doc("a", 1), status)
        retire(s, make_doc("a", 1), RetiredStatus.WITHDRAWN)
        assert DocumentRepo(s).status(document_id) == status


def test_retiring_an_unknown_paper_stores_nothing(session_factory):
    with session_factory.begin() as s:
        retire(s, make_doc("a", 1), RetiredStatus.WITHDRAWN)
        assert s.query(Document).count() == 0


def test_only_older_versions_of_the_same_family_are_retired(session_factory):
    with session_factory.begin() as s:
        ids = {
            (family, version): store(s, make_doc(family, version))
            for family, version in [("a", 1), ("a", 2), ("a", 3), ("b", 1)]
        }
        retire_older_versions(s, make_doc("a", 2))
        repo = DocumentRepo(s)
        assert {key: repo.status(i) for key, i in ids.items()} == {
            ("a", 1): "old_version",
            ("a", 2): "parsed",
            ("a", 3): "parsed",
            ("b", 1): "parsed",
        }
