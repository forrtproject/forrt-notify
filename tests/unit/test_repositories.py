from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from forrt_notify.models.db import (
    Base,
    Document,
    DocumentArtifact,
    DocumentRelatedDoi,
    FindingRow,
    Notification,
    NotificationFinding,
    Reference,
    SentFamily,
    make_engine,
    make_session_factory,
)
from forrt_notify.models.repositories import (
    ArtifactRepo,
    DocumentRepo,
    FindingRepo,
    PipelineRunRepo,
    ReferenceRepo,
    SyncStateRepo,
)
from forrt_notify.models.schemas import ExtractedReference, SourceDocument, WorkType


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with make_session_factory(engine)() as s:
        yield s


def _doc(**overrides) -> SourceDocument:
    data = {
        "source": "osf_preprints",
        "source_id": "abc12_v1",
        "work_family_id": "abc12",
        "version": 1,
        "work_type": WorkType.PREPRINT,
        "provider": "psyarxiv",
        "title": "A title",
        "doi": "10.31234/osf.io/abc12",
        "related_dois": ["10.1/x"],
        "landing_url": "https://osf.io/abc12",
        "file_url": "https://osf.io/download/abc12",
        "file_mime": "application/pdf",
        "published_at": datetime(2026, 10, 1, 12, 0, tzinfo=UTC),
        "metadata": {"is_latest_version": True},
    }
    data.update(overrides)
    return SourceDocument(**data)


def test_upsert_new_document_is_created(session: Session):
    doc_id, created = DocumentRepo(session).upsert(_doc())
    assert created is True
    assert doc_id > 0


def test_upsert_existing_updates_in_place(session: Session):
    repo = DocumentRepo(session)
    first_id, _ = repo.upsert(_doc())
    second_id, created = repo.upsert(_doc(title="New title"))
    assert (second_id, created) == (first_id, False)
    stored = repo.get_by_source_id("abc12_v1")
    assert stored is not None
    assert stored.title == "New title"


def test_get_by_source_id_round_trips(session: Session):
    repo = DocumentRepo(session)
    doc = _doc()
    repo.upsert(doc)
    session.expire_all()
    assert repo.get_by_source_id("abc12_v1") == doc


def test_non_utc_published_at_keeps_the_instant(session: Session):
    repo = DocumentRepo(session)
    local = datetime(2026, 10, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))
    repo.upsert(_doc(published_at=local))
    session.expire_all()
    stored = repo.get_by_source_id("abc12_v1")
    assert stored is not None
    assert stored.published_at == datetime(2026, 10, 1, 10, 0, tzinfo=UTC)
    assert stored.published_at.utcoffset() == timedelta(0)


def test_get_by_source_id_missing(session: Session):
    assert DocumentRepo(session).get_by_source_id("nope") is None


def test_sync_state_round_trip(session: Session):
    repo = SyncStateRepo(session)
    assert repo.get("osf_preprints") is None
    repo.set("osf_preprints", {"date_published": "2026-10-01T00:00:00+00:00"})
    repo.set("osf_preprints", {"date_published": "2026-10-02T00:00:00+00:00"})
    session.expire_all()
    assert repo.get("osf_preprints") == {"date_published": "2026-10-02T00:00:00+00:00"}


def test_pipeline_run_start_finish(session: Session):
    repo = PipelineRunRepo(session)
    pk = repo.start(stage="ingest", source="osf_preprints", run_id="r1")
    repo.finish(pk, items_processed=3, errors_count=1, meta={"k": "v"})
    from forrt_notify.models.db import PipelineRun

    row = session.get(PipelineRun, pk)
    assert row is not None
    assert (row.items_processed, row.errors_count) == (3, 1)
    assert row.meta_json == {"run_id": "r1", "k": "v"}
    assert row.finished_at is not None


def _notification(doc_id: int, status: str = "dry_run") -> Notification:
    return Notification(document_id=doc_id, recipient_policy="dry", status=status)


def _related(session: Session, doc_id: int) -> set[str]:
    rows = session.scalars(
        select(DocumentRelatedDoi.doi).where(DocumentRelatedDoi.document_id == doc_id)
    )
    return set(rows)


def test_upsert_replaces_related_dois(session: Session):
    repo = DocumentRepo(session)
    doc_id, _ = repo.upsert(_doc(related_dois=["a", "b"]))
    assert _related(session, doc_id) == {"a", "b"}
    same_id, created = repo.upsert(_doc(related_dois=["b", "c"]))
    assert (same_id, created) == (doc_id, False)
    assert _related(session, doc_id) == {"b", "c"}
    session.expire_all()
    stored = repo.get_by_source_id("abc12_v1")
    assert stored is not None
    assert stored.related_dois == ["b", "c"]


def test_related_doi_lookup_by_doi_returns_document(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc(related_dois=["10.1/self"]))
    found = session.scalars(
        select(DocumentRelatedDoi.document_id).where(DocumentRelatedDoi.doi == "10.1/self")
    ).all()
    assert found == [doc_id]


def test_duplicate_related_dois_in_input_are_stored_once(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc(related_dois=["a", "a"]))
    assert _related(session, doc_id) == {"a"}


def test_sent_family_is_unique(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc())
    first, second = _notification(doc_id, "sent"), _notification(doc_id, "sent")
    session.add_all([first, second])
    session.flush()
    session.add(SentFamily(work_family_id="abc12", notification_id=first.id))
    session.flush()
    session.add(SentFamily(work_family_id="abc12", notification_id=second.id))
    with pytest.raises(IntegrityError):
        session.flush()


def test_notification_findings_composite_pk_rejects_duplicates(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc())
    note = _notification(doc_id)
    finding = FindingRow(
        document_id=doc_id,
        check_module="m",
        category="c",
        original_doi="10.1/o",
        confidence="high",
    )
    session.add_all([note, finding])
    session.flush()
    session.add(NotificationFinding(notification_id=note.id, finding_id=finding.id))
    session.flush()
    session.add(NotificationFinding(notification_id=note.id, finding_id=finding.id))
    with pytest.raises(IntegrityError):
        session.flush()


def _finding(**kw) -> FindingRow:
    return FindingRow(check_module="m", category="c", confidence="high", **kw)


def _doc_and_ref(session: Session) -> tuple[int, int]:
    doc_id, _ = DocumentRepo(session).upsert(_doc())
    ref = Reference(document_id=doc_id, ref_index=0, raw_citation="x")
    session.add(ref)
    session.flush()
    return doc_id, ref.id


def test_finding_by_reference_only_is_valid(session: Session):
    _, ref_id = _doc_and_ref(session)
    session.add(_finding(reference_id=ref_id))
    session.flush()


def test_finding_by_document_and_doi_is_valid(session: Session):
    doc_id, _ = _doc_and_ref(session)
    session.add(_finding(document_id=doc_id, original_doi="10.1/o"))
    session.flush()


@pytest.mark.parametrize(
    "fields",
    [
        {"reference_id": 1, "document_id": 1},
        {"reference_id": 1, "original_doi": "10.1/o"},
        {"reference_id": 1, "document_id": 1, "original_doi": "10.1/o"},
        {},
        {"document_id": 1},
        {"original_doi": "10.1/o"},
    ],
)
def test_finding_violating_reference_xor_document_rejected(session: Session, fields):
    _doc_and_ref(session)
    session.add(_finding(**fields))
    with pytest.raises(IntegrityError):
        session.flush()


def test_multiple_dry_run_notifications_allowed(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc())
    session.add_all([_notification(doc_id), _notification(doc_id)])
    session.flush()
    assert session.query(Notification).count() == 2
    assert session.query(Document).count() == 1


def test_deleting_document_cascades_related_dois(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc(related_dois=["a", "b"]))
    session.execute(delete(Document).where(Document.id == doc_id))
    assert _related(session, doc_id) == set()


def test_deleting_notification_cascades_findings(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc())
    note = _notification(doc_id)
    finding = FindingRow(
        document_id=doc_id, check_module="m", category="c", original_doi="o", confidence="high"
    )
    session.add_all([note, finding])
    session.flush()
    session.add(NotificationFinding(notification_id=note.id, finding_id=finding.id))
    session.flush()
    session.execute(delete(Notification).where(Notification.id == note.id))
    assert session.scalars(select(NotificationFinding)).all() == []


def test_sent_family_requires_existing_notification(session: Session):
    session.add(SentFamily(work_family_id="abc12", notification_id=999))
    with pytest.raises(IntegrityError):
        session.flush()


def test_pending_for_parse_filters_and_orders_by_id(session: Session):
    repo = DocumentRepo(session)
    a, _ = repo.upsert(_doc(source_id="a", work_family_id="a"))
    no_file, _ = repo.upsert(_doc(source_id="b", work_family_id="b", file_url=None))
    parsed, _ = repo.upsert(_doc(source_id="c", work_family_id="c"))
    d, _ = repo.upsert(_doc(source_id="d", work_family_id="d"))
    repo.set_status(parsed, "parsed")

    assert [i for i, _ in repo.pending_for_parse(10)] == [a, d]
    assert [i for i, _ in repo.pending_for_parse(1)] == [a]
    assert repo.pending_for_parse(10)[0][1].source_id == "a"
    assert [i for i, _ in repo.without_file(10)] == [no_file]


def test_pending_for_parse_excludes_mime_types_but_keeps_unknown_mime(session: Session):
    repo = DocumentRepo(session)
    docx, _ = repo.upsert(_doc(source_id="a", work_family_id="a", file_mime="application/msword"))
    pdf, _ = repo.upsert(_doc(source_id="b", work_family_id="b", file_mime="application/pdf"))
    unknown, _ = repo.upsert(_doc(source_id="c", work_family_id="c", file_mime=None))
    excluded = {"application/msword"}

    assert [i for i, _ in repo.pending_for_parse(10, excluded)] == [pdf, unknown]
    assert [i for i, _ in repo.pending_for_parse(1, excluded)] == [pdf]
    assert [i for i, _ in repo.pending_for_parse(10)] == [docx, pdf, unknown]
    assert repo.count_pending_with_mime(excluded) == 1


def test_pending_for_parse_include_unsupported(session: Session):
    repo = DocumentRepo(session)
    a, _ = repo.upsert(_doc(source_id="a", work_family_id="a"))
    u, _ = repo.upsert(_doc(source_id="b", work_family_id="b"))
    c, _ = repo.upsert(_doc(source_id="c", work_family_id="c"))
    repo.set_status(u, "unsupported")
    repo.set_status(c, "skipped")

    assert [i for i, _ in repo.pending_for_parse(10)] == [a]
    assert [i for i, _ in repo.pending_for_parse(10, include_unsupported=True)] == [a, u]


def test_set_status_round_trip(session: Session):
    repo = DocumentRepo(session)
    doc_id, _ = repo.upsert(_doc())
    repo.set_status(doc_id, "parsed")
    assert session.get(Document, doc_id).status == "parsed"


def test_set_status_unknown_document_raises(session: Session):
    with pytest.raises(LookupError):
        DocumentRepo(session).set_status(999, "parsed")


def test_artifact_record_upserts_on_document_and_sha(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc())
    repo = ArtifactRepo(session)
    repo.record(doc_id, "a" * 64, "tei/one.xml", datetime(2026, 10, 1, tzinfo=UTC))
    repo.record(doc_id, "a" * 64, "tei/two.xml", datetime(2026, 10, 2, tzinfo=UTC))
    repo.record(doc_id, "b" * 64, "tei/three.xml", datetime(2026, 10, 3, tzinfo=UTC))
    rows = session.scalars(select(DocumentArtifact).order_by(DocumentArtifact.id)).all()
    assert [(r.file_sha256, r.tei_ref) for r in rows] == [
        ("a" * 64, "tei/two.xml"),
        ("b" * 64, "tei/three.xml"),
    ]
    assert rows[0].parsed_at == datetime(2026, 10, 2, tzinfo=UTC)


def _ref(i: int, **kw) -> ExtractedReference:
    return ExtractedReference(ref_index=i, raw_citation=f"cite {i}", **kw)


def test_reference_replace_keeps_only_latest_set(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc())
    repo = ReferenceRepo(session)
    repo.replace(doc_id, [_ref(0), _ref(1)])
    repo.replace(doc_id, [_ref(1, doi="10.1/z", doi_source="grobid", match_distance=0.25)])
    assert repo.list_for_document(doc_id) == [
        _ref(1, doi="10.1/z", doi_source="grobid", match_distance=0.25)
    ]


def test_reference_list_orders_by_ref_index_and_scopes_to_document(session: Session):
    docs = DocumentRepo(session)
    one, _ = docs.upsert(_doc(source_id="a", work_family_id="a"))
    two, _ = docs.upsert(_doc(source_id="b", work_family_id="b"))
    repo = ReferenceRepo(session)
    repo.replace(one, [_ref(2), _ref(0), _ref(1)])
    repo.replace(two, [_ref(0)])
    repo.replace(two, [])
    assert [r.ref_index for r in repo.list_for_document(one)] == [0, 1, 2]
    assert repo.list_for_document(two) == []


def test_duplicate_reference_index_is_rejected(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc())
    session.add_all(
        [
            Reference(document_id=doc_id, ref_index=0, raw_citation="x"),
            Reference(document_id=doc_id, ref_index=0, raw_citation="y"),
        ]
    )
    with pytest.raises(IntegrityError):
        session.flush()


def test_pending_for_enrich_only_parsed(session: Session):
    repo = DocumentRepo(session)
    a, _ = repo.upsert(_doc(source_id="a", work_family_id="a"))
    b, _ = repo.upsert(_doc(source_id="b", work_family_id="b"))
    c, _ = repo.upsert(_doc(source_id="c", work_family_id="c"))
    repo.set_status(a, "parsed")
    repo.set_status(b, "enriched")
    assert [i for i, _ in repo.pending_for_enrich(10)] == [a]
    repo.set_status(c, "parsed")
    assert [i for i, _ in repo.pending_for_enrich(1)] == [a]


def test_latest_for_document(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc())
    repo = ArtifactRepo(session)
    assert repo.latest_for_document(doc_id) is None
    repo.record(doc_id, "a" * 64, "1/old.tei.xml", datetime(2026, 10, 1, tzinfo=UTC))
    repo.record(doc_id, "b" * 64, "1/new.jats.xml", datetime(2026, 10, 2, tzinfo=UTC))
    assert repo.latest_for_document(doc_id) == ("b" * 64, "1/new.jats.xml")


def test_update_enrichment_updates_by_ref_index(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc())
    repo = ReferenceRepo(session)
    repo.replace(doc_id, [_ref(0), _ref(1)])
    repo.update_enrichment(
        doc_id,
        [_ref(1, doi="10.1/z", doi_source="crossref", match_distance=0.5), _ref(7, doi="10.1/n")],
    )
    got = repo.list_for_document(doc_id)
    assert [r.doi for r in got] == [None, "10.1/z"]
    assert got[1].doi_source == "crossref" and got[1].match_distance == 0.5
    assert len(got) == 2


def _seed_enriched(session: Session, refs: list[ExtractedReference]) -> int:
    doc_id, _ = DocumentRepo(session).upsert(_doc(related_dois=["10.1000/sibling"]))
    ReferenceRepo(session).replace(doc_id, refs)
    DocumentRepo(session).set_status(doc_id, "enriched")
    return doc_id


def _flora_finding(original_doi: str, **kw):
    from forrt_notify.models.schemas import Finding, FindingCategory

    fields = {
        "check_module": "flora_replications",
        "category": FindingCategory.UNCITED_REPLICATION,
        "original_doi": original_doi,
        "original_citation": "Orig (2013)",
        "evidence_doi": "10.1000/rep",
        "evidence_url": "https://doi.org/10.1000/rep",
        "summary": "A summary.",
        "confidence": "ungated",
        "match_distance": 0.5,
        "payload": {"outcome": "failed"},
    }
    return Finding(**{**fields, **kw})


def test_pending_for_check_returns_enriched_with_related_dois(session: Session):
    doc_id = _seed_enriched(session, [])
    DocumentRepo(session).upsert(_doc(source_id="other_v1", work_family_id="other"))
    pending = DocumentRepo(session).pending_for_check(10)
    assert [(i, d.related_dois) for i, d in pending] == [(doc_id, ["10.1000/sibling"])]
    assert DocumentRepo(session).pending_for_check(0) == []


def test_reference_ids_by_doi_takes_lowest_ref_index(session: Session):
    doc_id = _seed_enriched(
        session,
        [
            ExtractedReference(ref_index=0, raw_citation="a", doi=None),
            ExtractedReference(ref_index=1, raw_citation="b", doi="10.1000/ORIG"),
            ExtractedReference(ref_index=2, raw_citation="c", doi="10.1000/orig"),
        ],
    )
    ids = ReferenceRepo(session).reference_ids_by_doi(doc_id)
    lowest = session.scalar(
        select(Reference.id).where(Reference.document_id == doc_id, Reference.ref_index == 1)
    )
    assert ids == {"10.1000/orig": lowest}


def test_finding_linked_to_reference_stores_no_copy_and_round_trips(session: Session):
    doc_id = _seed_enriched(
        session,
        [ExtractedReference(ref_index=1, raw_citation="b", doi="10.1000/orig", match_distance=0.2)],
    )
    ids = ReferenceRepo(session).reference_ids_by_doi(doc_id)
    finding = _flora_finding("10.1000/orig", match_distance=0.2)
    assert FindingRepo(session).add(doc_id, "flora_replications", [finding], ids) == 1
    row = session.scalars(select(FindingRow)).one()
    assert (row.reference_id, row.document_id, row.original_doi) == (
        ids["10.1000/orig"],
        None,
        None,
    )
    assert row.gate_status == "ungated"
    assert FindingRepo(session).list_for_document(doc_id) == [finding]


def test_finding_without_reference_uses_document_and_original_doi(session: Session):
    doc_id = _seed_enriched(session, [])
    finding = _flora_finding("10.1000/orig")
    FindingRepo(session).add(doc_id, "flora_replications", [finding], {})
    row = session.scalars(select(FindingRow)).one()
    assert (row.reference_id, row.document_id, row.original_doi) == (None, doc_id, "10.1000/orig")
    assert FindingRepo(session).list_for_document(doc_id) == [finding]


def test_linked_finding_does_not_copy_citation_equal_to_raw_citation(session: Session):
    doc_id = _seed_enriched(
        session, [ExtractedReference(ref_index=1, raw_citation="raw b", doi="10.1000/orig")]
    )
    ids = ReferenceRepo(session).reference_ids_by_doi(doc_id)
    same = _flora_finding("10.1000/orig", original_citation="raw b", match_distance=None)
    FindingRepo(session).add(doc_id, "flora_replications", [same], ids)
    row = session.scalars(select(FindingRow)).one()
    assert "original_citation" not in row.payload_json["_stored"]
    assert FindingRepo(session).list_for_document(doc_id) == [same]


def test_module_payload_key_named_like_stored_field_survives(session: Session):
    doc_id = _seed_enriched(session, [])
    finding = _flora_finding("10.1000/orig", payload={"_summary": "mine", "summary": "x"})
    FindingRepo(session).add(doc_id, "flora_replications", [finding], {})
    assert FindingRepo(session).list_for_document(doc_id) == [finding]


def test_add_twice_leaves_one_set_linked_and_unlinked(session: Session):
    doc_id = _seed_enriched(
        session, [ExtractedReference(ref_index=1, raw_citation="b", doi="10.1000/orig")]
    )
    ids = ReferenceRepo(session).reference_ids_by_doi(doc_id)
    findings = [_flora_finding("10.1000/orig"), _flora_finding("10.1000/other")]
    for _ in range(2):
        FindingRepo(session).add(doc_id, "flora_replications", findings, ids)
    assert len(session.scalars(select(FindingRow)).all()) == 2


def test_add_keeps_other_modules_and_gated_findings(session: Session):
    doc_id = _seed_enriched(session, [])
    FindingRepo(session).add(
        doc_id, "other", [_flora_finding("10.1000/a", check_module="other")], {}
    )
    FindingRepo(session).add(doc_id, "flora_replications", [_flora_finding("10.1000/a")], {})
    gated = session.scalars(select(FindingRow).where(FindingRow.check_module != "other")).one()
    gated.gate_status = "auto_pass"
    FindingRepo(session).add(doc_id, "flora_replications", [_flora_finding("10.1000/a")], {})
    assert len(session.scalars(select(FindingRow)).all()) == 3


def test_doi_source_is_rebuilt_from_reference_not_stored(session: Session):
    doc_id = _seed_enriched(
        session,
        [ExtractedReference(ref_index=1, raw_citation="b", doi="10.1000/orig", doi_source="raw")],
    )
    ids = ReferenceRepo(session).reference_ids_by_doi(doc_id)
    findings = [_flora_finding("10.1000/orig"), _flora_finding("10.1000/unlinked")]
    FindingRepo(session).add(doc_id, "flora_replications", findings, ids)
    assert all("doi_source" not in r.payload_json for r in session.scalars(select(FindingRow)))
    linked, unlinked = FindingRepo(session).list_for_document(doc_id)
    assert linked.payload["doi_source"] == "raw"
    assert "doi_source" not in unlinked.payload


def test_module_returning_nothing_clears_its_ungated_findings(session: Session):
    doc_id = _seed_enriched(session, [])
    repo = FindingRepo(session)
    repo.add(doc_id, "flora_replications", [_flora_finding("10.1000/a")], {})
    repo.add(doc_id, "flora_replications", [], {})
    assert session.scalars(select(FindingRow)).all() == []
