from datetime import UTC, datetime

from forrt_notify.models.schemas import SourceDocument, WorkType


def _doc(**overrides: object) -> SourceDocument:
    fields: dict[str, object] = {
        "source": "osf_preprints",
        "source_id": "abcde_v2",
        "work_family_id": "abcde",
        "version": 2,
        "work_type": WorkType.PREPRINT,
        "provider": "psyarxiv",
        "title": "A title",
        "doi": "10.31234/osf.io/abcde",
        "related_dois": ["10.1000/vor"],
        "landing_url": "https://osf.io/abcde",
        "published_at": datetime(2026, 9, 17, tzinfo=UTC),
        "metadata": {"is_latest_version": True},
    }
    fields.update(overrides)
    return SourceDocument.model_validate(fields)


def test_source_document_json_round_trip() -> None:
    doc = _doc()
    assert SourceDocument.model_validate_json(doc.model_dump_json()) == doc


def test_work_type_from_value() -> None:
    assert WorkType("stage1_rr") is WorkType.STAGE1_RR


def test_default_collections_are_not_shared() -> None:
    a = SourceDocument(
        source="s",
        source_id="1",
        work_family_id="1",
        work_type=WorkType.PREPRINT,
        title="t",
        landing_url="u",
        published_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    b = a.model_copy(deep=True)
    a.related_dois.append("10.1000/x")
    a.metadata["k"] = 1
    assert b.related_dois == []
    assert b.metadata == {}
    c = SourceDocument(
        source="s",
        source_id="2",
        work_family_id="2",
        work_type=WorkType.PREPRINT,
        title="t",
        landing_url="u",
        published_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    assert c.related_dois is not a.related_dois
    assert c.metadata is not a.metadata
