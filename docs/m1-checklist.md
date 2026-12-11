# M1 checklist: Core Engine & Checks

This checks the M1 row of SPEC §14 against the repository. Each deliverable lists where it lives and which tests cover it. CI runs everything on every push: pytest, ruff, mypy, the frontend checks, and a Docker build.

| Deliverable (SPEC §14) | Where | Tests |
|---|---|---|
| Repo scaffold | `pyproject.toml`, `src/forrt_notify/`, `cli.py`, `config.py`, `.github/workflows/ci.yml` | `tests/unit/test_cli.py`, `test_config.py`, `test_logging.py` |
| SQLAlchemy/Alembic schema | `models/db.py`, `models/repositories.py`, `alembic/versions/0001`–`0005` | `tests/integration/test_migrations.py`, `tests/unit/test_repositories.py` |
| Docker + GROBID dev stack | `docker-compose.yml` (Postgres, GROBID 0.8.2.1, `pipeline` profile), `Dockerfile` | CI `docker` job: build, `--help`, `db upgrade` |
| `osf_preprints` adapter | `sources/osf_preprints.py`, `sources/osf_versions.py`, `sources/ingest.py` | `tests/unit/test_osf_preprints.py`, `test_osf_versions.py`, `tests/integration/test_ingest.py` |
| Parsing / enrichment | `parsing/` (download, GROBID, TEI/JATS, raw DOIs, Crossref, OpenAlex, citation distance), `pipeline/parse.py`, `pipeline/enrich.py` | `tests/unit/test_grobid.py`, `test_tei_parser.py`, `test_jats_parser.py`, `test_crossref.py`, `test_openalex.py`, `test_citation_distance.py`, `tests/integration/test_parse_stage.py`, `test_enrich_stage.py` |
| `flora_replications` + `retractions` modules | `checks/flora_replications.py`, `checks/retractions.py`, `pipeline/check.py` | `tests/unit/test_flora_replications.py`, `test_retractions.py`, `tests/integration/test_check_stage.py` |
| Gating + review CLI | `gating/validator.py`, `gating/review_queue.py`, `gating/send_rule.py`, `forrt-notify review …`, `forrt-notify calibrate` | `tests/unit/test_gate_validator.py`, `test_review_queue.py`, `test_send_rule.py`, `test_calibration.py`, `tests/integration/test_gate_stage.py`, `test_review_cli.py` |
| Unified renderer + `DryRunSink` | `rendering/`, `delivery/sinks.py`, `pipeline/deliver.py` | `tests/unit/test_renderer.py`, `test_render_context.py`, `test_delivery.py`, `tests/integration/test_deliver_stage.py` |
| Full fixture test suite | `tests/fixtures/` (OSF, GROBID, JATS, enrich, FLoRA, retractions, rendering) | No test touches the network. |

Also built during M1:
- `run-all` with a pipeline lease;
- `check-one`;
- the read-only progress dashboard;
- a weekly dry-run workflow (`.github/workflows/dry-run.yml`), which writes notifications only to files.

## Still open

- **Thresholds (Q2).** `auto_pass_max = 0.22` and `review_max = 0.35` are the spec's starting values. v1's audit data is in v1's DynamoDB, not its repo. Once someone exports and labels a sample, `forrt-notify calibrate sample.csv` reports how the bands sort it and suggests values. It reads v1's export columns directly.
- **Sign-off check (Q7).** The proposal is a dry run on about 50 OSF preprints posted after 17 Sep 2026, with every finding hand-checked and zero false positives required. Until that is agreed, M1 counts as done when the deliverables above exist and their tests pass.
- **No live email.** Delivery defaults to the dry-run sink, and live sending stays locked (`delivery.live_sending_enabled = false`). Turning it on is an M2 and ops decision.
