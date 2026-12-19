# FORRT Notify

> **Status:** Specification & initial scaffolding (rebuild of [FLoRA Notify v1](https://github.com/forrtproject/flora-preprint-notifier) into a modular, multi-source, multi-check pre-publication screening engine).

**FORRT Notify** screens openly available preprints, Registered Reports, and preregistrations for cited studies that have uncited replication attempts (via [FLoRA](https://forrt.org/flora/)) or post-publication integrity notices (Retractions and Expressions of Concern via Crossref's open Retraction Watch dataset). Its goal is to surface relevant evidence while authors can still act on it—before peer review concludes or a study is published.

See **[SPEC.md](SPEC.md)** for the full architecture, interfaces, check rules, gating logic, and milestone plan.

## Architecture at a glance

```mermaid
flowchart LR
    subgraph Sources["Source Adapters (Phase 1 & 2)"]
        OSF["OSF Preprints\n(incl. PsyArXiv)"]
        PCI["PCI Registered Reports\n(Stage 1 RR priority)"]
        ZPID["ZPID PsychArchives"]
        REG["OSF Registries\n(Phase 2)"]
    end

    subgraph Core["FORRT Notify Core (Public)"]
        ING["Ingest & Version Dedup"]
        PARSE["Fetch & Parse\n(GROBID / TEI)"]
        ENRICH["DOI Enrichment\n(Crossref + OpenAlex)"]
        subgraph Checks["Pluggable Check Modules"]
            FLORA["FLoRA Replications"]
            RET["Retractions & EoCs"]
            EXT["Future Checks\n(Metacheck, PreCheck, PubPeer)"]
        end
        GATE["Automated Gating"]
        RENDER["Unified Renderer\n(Responsible Framing)"]
        DB[("SQLAlchemy / Alembic\nSQLite dev · Postgres prod")]
        METRICS["Anonymised Metrics Export"]
    end

    subgraph Delivery["Pluggable Delivery Sinks"]
        DRY["Built-in Dry-Run /\nJSON File Sink"]
        OPS["External Delivery Plugins\n(Private FORRT Ops or\nPlatform Webhooks)"]
    end

    Sources --> ING --> PARSE --> ENRICH --> Checks --> GATE --> RENDER --> Delivery
    Core <--> DB
    DB --> METRICS
```

## Public core vs. private operational delivery

This repository intentionally contains only the **open, auditable scientific engine**:

- Source ingestion adapters, document/reference parsing, and DOI enrichment
- Pluggable check modules (`flora_replications`, `retractions`, and entry points for future checks)
- Match validation and confidence gating
- Transparent notification templates and framing (so authors, editors, and platforms can audit exactly what is generated and why)
- Anonymised operational metrics export (zero PII)
- Safe local sinks (`DryRunSink`, `JsonFileSink`) and typed plugin protocols for external delivery

Corresponding-author email extraction from PDFs, live email sending, opt-out/suppression operations, and production deployment secrets/manifests live in a separate **private** FORRT operational repository ([`forrtproject/forrt-notify-ops`](https://github.com/forrtproject/forrt-notify-ops), FORRT team access only) that installs `forrt-notify` as a library and registers delivery plugins via Python entry points. Separating these layers prevents publishing a turnkey academic email-harvesting toolkit while keeping the screening engine open for inspection and direct integration by preprint servers and platforms (such as OSF, PCI, ZPID, or Metacheck).

## Sources

`run-all` fetches from every source listed under `[ingest] sources` in `config/default.toml`. Use `--source` to fetch from one only.

| Source | What it fetches |
|---|---|
| `osf_preprints` | OSF Preprints, including PsyArXiv |
| `psycharchives` | The Preprint collection of ZPID PsychArchives |

Papers whose file is not public are stored but skipped.

## Docker

```bash
docker build -t forrt-notify .
docker run --rm forrt-notify --help
docker compose --profile pipeline up pipeline   # Postgres + GROBID + db upgrade + run-all --limit 50
```

The image runs as a non-root user and delivery stays dry-run only; no live sending is configured.

## Running the tests on Postgres

The tests run on SQLite by default. Set `TEST_DATABASE_URL` to run them on Postgres; the database name must contain `test`, and each test uses its own `t_…` schema.

```
docker compose up -d postgres
docker compose exec postgres createdb -U notify notify_test
TEST_DATABASE_URL=postgresql+psycopg://notify:notify@localhost:5432/notify_test uv run pytest -q
```

## Calibrating thresholds

```bash
forrt-notify calibrate sample.csv
```

The CSV needs a `correct` column (yes/no) and a distance: `match_distance`, or `raw_reference_grobid` + `apa_reference`, or `raw_citation` + `formatted_citation`. It shows how the current cutoff (`auto_pass_max`) sorts them and suggests a new one; use `--label-column` for a different label column.

## Key documents & links

- **[SPEC.md](SPEC.md)** — Full technical specification and milestone roadmap
- **[Issues](https://github.com/forrtproject/forrt-notify/issues)** — Ordered implementation breakdown
- **Predecessor (v1 RCT):** [`forrtproject/flora-preprint-notifier`](https://github.com/forrtproject/flora-preprint-notifier) (paused after the randomised trial ended on 17 September 2026)
- **Project overview:** [Making Replications Count (FORRT)](https://forrt.org/marco)

## License

MIT — see [LICENSE](LICENSE).
