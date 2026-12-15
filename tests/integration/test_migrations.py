import json
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from typer.testing import CliRunner

from alembic import command
from forrt_notify.cli import app
from forrt_notify.models.db import Base

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def db_url(database_url: str, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.chdir(REPO_ROOT)
    return database_url


def test_upgrade_head_matches_models(db_url: str):
    command.upgrade(Config(str(REPO_ROOT / "alembic.ini")), "head")
    engine = sa.create_engine(db_url)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_db_upgrade_cli(db_url: str):
    result = CliRunner().invoke(app, ["db", "upgrade"])
    assert result.exit_code == 0, result.output
    assert "documents" in sa.inspect(sa.create_engine(db_url)).get_table_names()


def _cfg() -> Config:
    return Config(str(REPO_ROOT / "alembic.ini"))


def test_related_dois_data_migrates_both_ways(db_url: str):
    command.upgrade(_cfg(), "0001")
    engine = sa.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO documents (source, source_id, work_family_id, work_type, title, "
                "landing_url, related_dois, metadata_json, status, published_at, ingested_at) "
                "VALUES ('s', 'sid', 'fam', 'preprint', 't', 'u', :r, '{}', 'ingested', "
                "'2026-10-01 00:00:00', '2026-10-01 00:00:00')"
            ),
            {"r": '["x", "y"]'},
        )

    command.upgrade(_cfg(), "head")
    with engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT doi FROM document_related_dois ORDER BY doi")).all()
    assert [r[0] for r in rows] == ["x", "y"]

    command.downgrade(_cfg(), "0001")
    with engine.connect() as conn:
        raw = conn.execute(sa.text("SELECT related_dois FROM documents")).scalar_one()
    assert (json.loads(raw) if isinstance(raw, str) else raw) == ["x", "y"]


def test_sent_notifications_migrate_to_sent_families(db_url: str):
    command.upgrade(_cfg(), "0001")
    engine = sa.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO documents (id, source, source_id, work_family_id, work_type, title, "
                "landing_url, related_dois, metadata_json, status, published_at, ingested_at) "
                "VALUES (1, 's', 'sid', 'fam', 'preprint', 't', 'u', '[]', '{}', 'ingested', "
                "'2026-10-01 00:00:00', '2026-10-01 00:00:00')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO notifications (id, work_family_id, document_id, finding_ids_json, "
                "recipient_policy, status) VALUES (7, 'fam', 1, '[]', 'p', 'sent')"
            )
        )
    command.upgrade(_cfg(), "head")
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT work_family_id, notification_id FROM sent_families")
        ).all()
    assert [tuple(r) for r in rows] == [("fam", 7)]


def test_findings_survive_migration_both_ways(db_url: str):
    command.upgrade(_cfg(), "0001")
    engine = sa.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO documents (id, source, source_id, work_family_id, work_type, title, "
                "landing_url, related_dois, metadata_json, status, published_at, ingested_at) "
                "VALUES (1, 's', 'sid', 'fam', 'preprint', 't', 'u', '[]', '{}', 'ingested', "
                "'2026-10-01 00:00:00', '2026-10-01 00:00:00')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO findings (id, document_id, check_module, category, original_doi, "
                "confidence, gate_status, payload_json) "
                "VALUES (5, 1, 'm', 'c', '10.1/o', 'high', 'pending_review', '{}')"
            )
        )

    command.upgrade(_cfg(), "head")
    with engine.connect() as conn:
        row = conn.execute(
            sa.text("SELECT document_id, original_doi, reference_id FROM findings")
        ).one()
        assert tuple(row) == (1, "10.1/o", None)
        checks = {c["name"] for c in sa.inspect(conn).get_check_constraints("findings")}
    assert "ck_findings_reference_xor_document" in checks

    command.downgrade(_cfg(), "0001")
    with engine.connect() as conn:
        row = conn.execute(sa.text("SELECT document_id, original_doi FROM findings")).one()
    assert tuple(row) == (1, "10.1/o")


def test_reference_findings_get_document_and_doi_on_downgrade(db_url: str):
    command.upgrade(_cfg(), "head")
    engine = sa.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO documents (id, source, source_id, work_family_id, work_type, title, "
                "landing_url, metadata_json, status, published_at, ingested_at) "
                "VALUES (1, 's', 'sid', 'fam', 'preprint', 't', 'u', '{}', 'ingested', "
                "'2026-10-01 00:00:00', '2026-10-01 00:00:00')"
            )
        )
        conn.execute(
            sa.text(
                'INSERT INTO "references" (id, document_id, ref_index, raw_citation, doi) '
                "VALUES (3, 1, 0, 'x', '10.1/ref')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO findings (id, reference_id, check_module, category, confidence, "
                "gate_status, payload_json) VALUES (5, 3, 'm', 'c', 'high', 'auto_pass', '{}')"
            )
        )
    command.downgrade(_cfg(), "0001")
    with engine.connect() as conn:
        row = conn.execute(sa.text("SELECT document_id, original_doi FROM findings")).one()
    assert tuple(row) == (1, "10.1/ref")


def test_parse_constraints_round_trip(db_url: str):
    command.upgrade(_cfg(), "head")
    command.downgrade(_cfg(), "0002")
    engine = sa.create_engine(db_url)
    inspector = sa.inspect(engine)
    assert not inspector.get_unique_constraints("document_artifacts")
    assert not inspector.get_unique_constraints("references")

    command.upgrade(_cfg(), "head")
    inspector = sa.inspect(engine)
    assert "uq_document_artifacts_document_sha" in {
        c["name"] for c in inspector.get_unique_constraints("document_artifacts")
    }
    assert "uq_references_document_ref_index" in {
        c["name"] for c in inspector.get_unique_constraints("references")
    }
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_gate_status_check_rejects_unknown_value(db_url: str):
    command.upgrade(_cfg(), "head")
    engine = sa.create_engine(db_url)
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO documents (id, source, source_id, work_family_id, work_type, title, "
                "landing_url, metadata_json, status, published_at, ingested_at) "
                "VALUES (1, 's', 'sid', 'fam', 'preprint', 't', 'u', '{}', 'ingested', "
                "'2026-10-01 00:00:00', '2026-10-01 00:00:00')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO findings (document_id, original_doi, check_module, category, "
                "confidence, gate_status, payload_json) "
                "VALUES (1, '10.1/o', 'm', 'c', 'high', 'bogus', '{}')"
            )
        )


def test_0004_downgrade_roundtrip(db_url: str):
    command.upgrade(_cfg(), "head")
    command.downgrade(_cfg(), "0003")
    columns = {c["name"] for c in sa.inspect(sa.create_engine(db_url)).get_columns("findings")}
    assert not columns & {"gated_at", "reviewed_at", "review_note"}
    command.upgrade(_cfg(), "head")


def test_0010_settles_reviews_and_moves_papers_with_nothing_to_send(db_url: str):
    command.upgrade(_cfg(), "0009")
    engine = sa.create_engine(db_url)
    # document id -> (status, gate status of its finding)
    before = {
        1: ("gated", "auto_pass"),
        2: ("gated", "approved"),
        3: ("gated", "pending_review"),
        4: ("gated", "expired"),
        5: ("gated", None),
        6: ("notified", "rejected"),
        7: ("gated", "auto_pass"),
    }
    with engine.begin() as conn:
        for n, (status, gate_status) in before.items():
            conn.execute(
                sa.text(
                    "INSERT INTO documents (id, source, source_id, work_family_id, work_type, "
                    "title, landing_url, metadata_json, status, published_at, ingested_at) "
                    "VALUES (:n, 's', :sid, :sid, 'preprint', 't', 'u', '{}', :status, "
                    "'2026-10-01 00:00:00', '2026-10-01 00:00:00')"
                ),
                {"n": n, "sid": f"d{n}", "status": status},
            )
            if gate_status is None:
                continue
            # Document 7's finding belongs to a reference, not to the document.
            if n == 7:
                conn.execute(
                    sa.text(
                        'INSERT INTO "references" (id, document_id, ref_index, raw_citation, doi) '
                        "VALUES (1, 7, 0, 'x', '10.1/ref')"
                    )
                )
            conn.execute(
                sa.text(
                    "INSERT INTO findings (id, document_id, reference_id, original_doi, "
                    "check_module, category, confidence, gate_status, payload_json) "
                    "VALUES (:n, :doc, :ref, :doi, 'm', 'c', 'high', :gate, '{}')"
                ),
                {
                    "n": n,
                    "doc": None if n == 7 else n,
                    "ref": 1 if n == 7 else None,
                    "doi": None if n == 7 else "10.1/o",
                    "gate": gate_status,
                },
            )

    command.upgrade(_cfg(), "0010")
    with engine.connect() as conn:
        statuses = dict(conn.execute(sa.text("SELECT id, status FROM documents")).all())
        gates = dict(conn.execute(sa.text("SELECT id, gate_status FROM findings")).all())
    assert statuses == {
        1: "gated",
        2: "gated",
        3: "nothing_to_send",
        4: "nothing_to_send",
        5: "nothing_to_send",
        6: "notified",
        7: "gated",
    }
    assert gates == {
        1: "auto_pass",
        2: "auto_pass",
        3: "rejected",
        4: "rejected",
        6: "rejected",
        7: "auto_pass",
    }
    columns = {c["name"] for c in sa.inspect(engine).get_columns("findings")}
    assert not columns & {"expires_at", "reviewed_at", "review_note"}

    command.downgrade(_cfg(), "0009")
    with engine.connect() as conn:
        moved_back = conn.execute(sa.text("SELECT status FROM documents WHERE id = 3")).scalar_one()
    assert moved_back == "gated"
    command.upgrade(_cfg(), "head")


def test_0005_downgrade_roundtrip(db_url: str):
    command.upgrade(_cfg(), "head")
    command.downgrade(_cfg(), "0004")
    indexes = {i["name"] for i in sa.inspect(sa.create_engine(db_url)).get_indexes("pipeline_runs")}
    assert "uq_pipeline_runs_active_lease" not in indexes
    command.upgrade(_cfg(), "head")


def test_error_message_column_migrates_both_ways(db_url: str):
    command.upgrade(_cfg(), "0007")
    engine = sa.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO documents (id, source, source_id, work_family_id, work_type, title, "
                "landing_url, metadata_json, status, published_at, ingested_at) "
                "VALUES (1, 's', 'sid', 'fam', 'preprint', 't', 'u', '{}', 'ingested', "
                "'2026-10-01 00:00:00', '2026-10-01 00:00:00')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO document_errors (document_id, stage, reason, attempts, last_at) "
                "VALUES (1, 'parse', 'no_file', 1, '2026-10-01 00:00:00')"
            )
        )

    command.upgrade(_cfg(), "0008")
    with engine.begin() as conn:
        assert conn.execute(sa.text("SELECT message FROM document_errors")).scalar_one() is None
        conn.execute(sa.text("UPDATE document_errors SET message = 'm'"))

    command.downgrade(_cfg(), "0007")
    with engine.connect() as conn:
        columns = [c["name"] for c in sa.inspect(conn).get_columns("document_errors")]
        assert "message" not in columns
        assert conn.execute(sa.text("SELECT reason FROM document_errors")).scalar_one() == "no_file"


def test_lookup_cache_migration_both_ways(db_url: str):
    command.upgrade(_cfg(), "0009")
    engine = sa.create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO doi_lookup_cache (source, query_key, doi, looked_up_at) "
                "VALUES ('crossref', :k, NULL, '2026-10-01 00:00:00')"
            ),
            {"k": "a" * 64},
        )
    command.downgrade(_cfg(), "0008")
    assert "doi_lookup_cache" not in sa.inspect(engine).get_table_names()


def test_0011_retires_stored_withdrawn_and_old_papers(db_url: str):
    command.upgrade(_cfg(), "0010")
    engine = sa.create_engine(db_url)
    latest = '{"is_latest_version": true, "date_withdrawn": null}'
    old = '{"is_latest_version": false, "date_withdrawn": null}'
    withdrawn = '{"is_latest_version": true, "date_withdrawn": "2026-12-01T00:00:00"}'
    # id -> (family, version, status, metadata, status after)
    papers = {
        1: ("a", 1, "parsed", old, "old_version"),
        2: ("b", 1, "skipped", withdrawn, "withdrawn"),
        3: ("c", 1, "parsed", latest, "old_version"),
        4: ("c", 2, "parsed", latest, "parsed"),
        5: ("d", 1, "notified", old, "notified"),
        6: ("e", 1, "nothing_to_send", old, "nothing_to_send"),
        7: ("f", 1, "parsed", latest, "parsed"),
        8: ("f", 2, "parsed", withdrawn, "withdrawn"),
        9: ("g", None, "parsed", "{}", "parsed"),
    }
    with engine.begin() as conn:
        for n, (family, version, status, metadata, _) in papers.items():
            conn.execute(
                sa.text(
                    "INSERT INTO documents (id, source, source_id, work_family_id, version, "
                    "work_type, title, landing_url, metadata_json, status, published_at, "
                    "ingested_at) VALUES (:n, 's', :sid, :family, :version, 'preprint', 't', 'u', "
                    ":metadata, :status, '2026-10-01 00:00:00', '2026-10-01 00:00:00')"
                ),
                {
                    "n": n,
                    "sid": f"d{n}",
                    "family": family,
                    "version": version,
                    "metadata": metadata,
                    "status": status,
                },
            )
            conn.execute(
                sa.text(
                    "INSERT INTO document_errors (document_id, stage, reason, attempts, last_at) "
                    "VALUES (:n, 'parse', 'x', 1, '2026-10-01 00:00:00')"
                ),
                {"n": n},
            )
    command.upgrade(_cfg(), "0011")
    with engine.connect() as conn:
        after = dict(conn.execute(sa.text("SELECT id, status FROM documents")).all())
        with_errors = set(conn.scalars(sa.text("SELECT document_id FROM document_errors")))
    assert after == {n: paper[4] for n, paper in papers.items()}
    assert with_errors == {4, 5, 6, 7, 9}
    command.downgrade(_cfg(), "0010")
    with engine.connect() as conn:
        left = set(conn.scalars(sa.text("SELECT status FROM documents")))
    engine.dispose()
    assert left == {"ingested", "parsed", "notified", "nothing_to_send"}
