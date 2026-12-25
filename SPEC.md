# FORRT Notify — Technical Specification (v2)

**Status:** Draft v1.0 (2026-12-01)  
**Owners:** Lukas Wallrich (PI), Keegan Vaz (Lead Developer), Lukas Röseler, Josefina Weinerova  
**Context:** UKRI Metascience Impact Grant (APP118755, WP2, Oct 2026 – Mar 2027) — transitioning [FLoRA Notify v1](https://github.com/forrtproject/flora-preprint-notifier) from a supervised OSF Preprints randomised trial into a clean, modular, standing pre-publication screening service.

---

## 1. Goals, Scope & System Boundary

### 1.1 Goals
1. **Modular, multi-source, multi-check pipeline:** Replace the trial-specific OSF/DynamoDB codebase with a clean Python package and stateless CLI/container that supports multiple scholarly platforms and multiple pluggable check modules.
2. **Self-contained January 2027 launch:** Operate reliably by screening publicly available documents without depending on platform-side integrations, while exposing clean interfaces so preprint servers (OSF/COS, ZPID, PCI) and partner screening tools (Metacheck, PreCheck) can integrate later.
3. **Unattended operation with high precision:** Remove all RCT randomisation/trial-arm complexity and human-in-the-loop email bottlenecks; fix v1's known edge cases (self-replication alerts, post-randomisation validation).
4. **Portable hosting:** Run identically on a developer laptop, in **GitHub Actions** (Docker), and as **Münster Kubernetes `CronJob`s**, with zero vendor lock-in.
5. **Openness & abuse prevention:** Keep the entire screening, checking, gating, and rendering engine public and auditable here; isolate PDF email extraction, live email sending, suppression/opt-out operations, and production credentials in a separate private operational package (`forrt-notify-ops`).

### 1.2 Explicit Non-Goals (in this repo)
- No randomised trial / author-cluster allocation / control-arm logic (trial ended 17 Sep 2026).
- No corresponding-author email scraping from PDFs, no bulk SMTP delivery credentials, and no personal email lists (those live strictly behind plugin interfaces in the private ops package).
- No LLM-based checks in v2.0 (v2.0 checks are deterministic, low-cost, and fast; LLM/external checks can plug in later via `CheckModule`).

---

## 2. Architecture Overview

### 2.1 Pipeline Stages

```mermaid
flowchart TD
    S1["1. Ingest (SourceAdapter)\nPoll new/updated works & deduplicate version families"]
    S2["2. Fetch & Parse\nDownload primary PDF/DOCX/XML -> LibreOffice (if needed) -> GROBID TEI"]
    S3["3. Extract & Enrich References\nParse TEI refs -> normalise DOIs -> Crossref + OpenAlex augmentation"]
    S4["4. Run Check Modules (CheckModule[])\nflora_replications + retractions (+ future plugins)"]
    S5["5. Gate & Validate\nExact/high-confidence auto-pass | Borderline -> review_queue (TTL) | Reject"]
    S6["6. Render Unified Notification\nCombine all passing findings into 1 message per work with responsible framing"]
    S7["7. Dispatch (NotificationSink plugin)\nBuilt-in DryRun/JsonFileSink, or external ops/webhook plugin"]

    S1 --> S2 --> S3 --> S4 --> S5 --> S6 --> S7
```

Every stage is **idempotent**, **bounded** (`--limit`, `--max-seconds`), and runnable either individually (`forrt-notify run --stage <name>`) or end-to-end (`forrt-notify run-all`). All stages exit cleanly when done; scheduling is external (GitHub Actions cron or Kubernetes `CronJob`).

### 2.2 Portability: Packaging, State Store & GROBID
- **Language & packaging:** Python 3.12+, managed with `uv` and `pyproject.toml`, packaged as an installable library (`forrt_notify`) with a Typer/Click CLI (`forrt-notify`) and a single multi-stage `Dockerfile`.
- **Database abstraction:** **SQLAlchemy 2.x + Alembic** migrations configured solely via `DATABASE_URL`:
  - **SQLite** (`sqlite:///./data/notify.db`) for local development and automated tests (zero external setup).
  - **PostgreSQL** (`postgresql+psycopg://...`) for production (e.g. managed Postgres when executing via GitHub Actions, switching seamlessly to Münster Kubernetes Postgres via `pg_dump` + changing `DATABASE_URL`).
- **GROBID:** Configured via `GROBID_URL` (local Docker Compose container in dev, GH Actions service container or remote endpoint in CI, internal K8s service in Münster).
- **Plugin discovery:** Standard Python entry points (`importlib.metadata.entry_points`) for three extension groups:
  - `forrt_notify.sources` — `SourceAdapter` implementations
  - `forrt_notify.checks` — `CheckModule` implementations
  - `forrt_notify.delivery` — `RecipientResolver`, `SuppressionChecker`, `NotificationSink` implementations

---

## 3. Proposed Repository Layout

```text
forrt-notify/
├── pyproject.toml                 # Package metadata, deps, entry points, ruff/mypy/pytest config
├── Dockerfile                     # Stateless CLI container image
├── docker-compose.yml             # Local dev stack (Postgres + GROBID)
├── config/
│   └── default.toml               # Non-secret defaults (thresholds, source flags, URLs, TTLs)
├── alembic/                       # Schema migrations (SQLite + Postgres compatible)
├── src/forrt_notify/
│   ├── cli.py                     # CLI: run, run-all, check-one, review, metrics, db
│   ├── config.py                  # Pydantic Settings (TOML + env overrides)
│   ├── models/
│   │   ├── schemas.py             # Pydantic v2 domain types (Document, Reference, Finding, ...)
│   │   └── db.py                  # SQLAlchemy ORM tables & repositories
│   ├── sources/
│   │   ├── base.py                # SourceAdapter protocol
│   │   ├── osf_preprints.py       # Phase 1: OSF Preprints (incl. PsyArXiv)
│   │   ├── pci_rr.py              # Phase 1: PCI Registered Reports (Stage 1 priority)
│   │   ├── psycharchives.py       # Phase 1: ZPID PsychArchives (OAI-PMH / REST API)
│   │   └── osf_registries.py      # Phase 2: OSF Registries (design + COS integration)
│   ├── parsing/
│   │   ├── downloader.py          # Primary file fetch + DOCX->PDF conversion
│   │   ├── grobid.py              # GROBID TEI client + disk/object cache
│   │   ├── tei_parser.py          # Extract structured citations & raw strings from TEI
│   │   └── enrich.py              # DOI normalisation + Crossref/OpenAlex DOI resolution
│   ├── checks/
│   │   ├── base.py                # CheckModule protocol + registry
│   │   ├── flora_replications.py  # FLoRA API / CSV lookup + self-replication & already-cited filters
│   │   └── retractions.py         # Crossref Retraction Watch CSV parser + status resolver
│   ├── gating/
│   │   ├── validator.py           # Citation distance scoring & 3-band routing
│   │   └── review_queue.py        # DB-backed optional review queue + TTL expiry
│   ├── rendering/
│   │   ├── renderer.py            # Combine findings -> structured NotificationPayload (HTML + text)
│   │   └── templates/             # Jinja2 templates (unified multi-check responsible framing)
│   ├── delivery/
│   │   ├── base.py                # RecipientResolver, SuppressionChecker, NotificationSink protocols
│   │   └── sinks.py               # Built-in DryRunSink & JsonFileSink (safe defaults)
│   ├── metrics/
│   │   └── export.py              # Anonymised operational metrics (JSON/CSV, zero PII)
│   └── pipeline.py                # Bounded stage orchestration + lease/retry handling
└── tests/
    ├── unit/                      # Pure unit tests for parsers, checks, gating, rendering
    ├── integration/               # End-to-end SQLite pipeline tests with recorded fixtures
    └── fixtures/                  # Recorded API responses, TEI XML, Retraction Watch & FLoRA slices
```

---

## 4. Core Domain Types & Plugin Interfaces

All inter-module boundaries use **Pydantic v2** models so external tools (Metacheck, PreCheck, OSF webhooks) can consume or emit the exact same JSON schemas.

```python
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol
from pydantic import BaseModel

class WorkType(StrEnum):
    PREPRINT = "preprint"
    STAGE1_RR = "stage1_rr"
    PREREGISTRATION = "preregistration"

class SourceDocument(BaseModel):
    source: str                      # e.g. "osf_preprints", "pci_rr", "psycharchives"
    source_id: str                   # Platform-native unique ID (version-specific)
    work_family_id: str              # Version-invariant ID for deduplication (e.g. OSF base ID)
    version: int | None = None
    work_type: WorkType
    provider: str | None = None      # Sub-provider, e.g. "psyarxiv"
    title: str
    doi: str | None = None           # Preprint / registration DOI (normalised lowercase)
    related_dois: list[str] = []     # Linked version-of-record DOI, sibling version DOIs
    landing_url: str
    file_url: str | None = None
    file_mime: str | None = None
    published_at: datetime
    metadata: dict[str, Any] = {}    # Source-specific metadata (never secrets)

class ExtractedReference(BaseModel):
    ref_index: int
    raw_citation: str
    doi: str | None = None           # Normalised lowercase DOI (without https://doi.org/)
    doi_source: str | None = None    # "grobid", "crossref", "openalex", "regex"
    match_distance: float | None = None  # Normalised Levenshtein distance if enriched
    title: str | None = None
    authors: list[str] = []
    year: int | None = None

class FindingCategory(StrEnum):
    UNCITED_REPLICATION = "uncited_replication"
    CITED_RETRACTION = "cited_retraction"
    CITED_EXPRESSION_OF_CONCERN = "cited_expression_of_concern"

class Finding(BaseModel):
    check_module: str                # e.g. "flora_replications", "retractions"
    category: FindingCategory
    original_doi: str                # The cited paper's DOI
    original_citation: str           # Formatted citation or raw reference string
    evidence_doi: str | None = None  # Replication DOI or Retraction/EoC notice DOI
    evidence_url: str | None = None  # Open-access link, FLoRA Atlas link, or notice URL
    summary: str                     # Concise, neutral explanation for authors
    confidence: str                  # "high" | "borderline" | "low"
    match_distance: float | None = None
    payload: dict[str, Any] = {}     # Module-specific structured metadata (e.g. outcome, OA link)

class SourceAdapter(Protocol):
    name: str
    def fetch_since(self, since: datetime, *, limit: int) -> list[SourceDocument]: ...
    def fetch_one(self, identifier: str) -> SourceDocument | None: ...

class CheckModule(Protocol):
    name: str
    def refresh_reference_data(self) -> None: ...
    def check(self, doc: SourceDocument, refs: list[ExtractedReference]) -> list[Finding]: ...

class NotificationSink(Protocol):
    name: str
    def send(self, payload: "RenderedNotification") -> "DeliveryResult": ...
```

### Single-Document / API-Ready Entry Point
In addition to batch scheduled runs, expose a clean CLI/library function:

```bash
forrt-notify check-one --doi 10.31234/osf.io/abcde --format json
forrt-notify check-one --pdf ./manuscript.pdf --format json
```

This makes FORRT Notify immediately testable on single manuscripts, usable in COS/Metacheck validation benchmarks, and trivial to wrap behind an HTTP webhook later.

---

## 5. Source Ingestion Adapters & Phasing

### Phase 1 (Target: January 2027 Launch)
1. **OSF Preprints (`osf_preprints`)**
   - Ingest via OSF v2 API (including PsyArXiv and other OSF preprint providers), respecting configurable `excluded_providers` (default: `["thesiscommons"]`) and date-window config.
   - Compute `work_family_id` by stripping `_vN` suffixes (porting `version_utils.py` from v1) and capture all sibling/version-of-record DOIs in `related_dois`.
   - Note: PsyArXiv API evolution is being monitored; keep provider endpoints configurable in `config/default.toml`.
2. **PCI Registered Reports (`pci_rr`) — Priority for Stage 1 RR**
   - Ingest publicly posted **Stage 1 Registered Reports** (and optionally Stage 2 preprints, configurable via `work_types`) via PCI RR's public feeds/API/metadata + linked protocol PDFs (e.g. OSF/Zenodo deposits).
   - Tag works with `WorkType.STAGE1_RR` so templates and recipient routing policies can tailor messaging for Stage 1 protocols (where authors are about to collect data and can still revise designs/hypotheses).
3. **ZPID PsychArchives (`psycharchives`)**
   - Implement an adapter against PsychArchives' public OAI-PMH / REST metadata endpoint + PDF links (final endpoint/filtering details to be locked once ZPID confirms API preferences; stubbed cleanly behind `SourceAdapter` so it can be enabled via config flag as soon as confirmed).

### Phase 2 (Target: February 2027)
4. **OSF Registries (`osf_registries`)**
   - Registrations differ from preprints: citations may sit inside structured registration form JSON fields, free-text markdown, or attached protocol PDFs/DOCX files.
   - Design a dedicated reference extractor combining structured text DOI/URL extraction + GROBID on attached files, coordinated with COS following the Dec 2026 / Jan 2027 scoping work.

### Cross-Source Deduplication
- Enforce **at most one notification per `work_family_id`** (and deduplicate identical `doi` across sources, e.g., a PCI Stage 1 RR hosted on OSF Preprints). When a new version arrives for an already-notified family, do not re-notify unless explicitly configured for a future opt-in re-check mode.

---

## 6. Parsing & Reference Enrichment

1. **File acquisition (`parsing/downloader.py`):** Download primary PDF/DOCX/XML with bounded timeouts, size caps, and safe temp cleanup. Convert `.docx` → `.pdf` via headless LibreOffice (`soffice`) when needed (as in v1).
2. **GROBID extraction (`parsing/grobid.py`):** Call `POST /api/processReferences` (with `includeRawCitations=1`) against `GROBID_URL`. Cache TEI XML by `(document_id, file_sha256)` so re-running downstream stages never re-hits GROBID.
3. **DOI enrichment (`parsing/enrich.py`):**
   - Normalise DOIs (lowercase, strip `https://doi.org/`, `doi:`, trailing punctuation, zero-width spaces, query/fragment strings — matching ORE's `doi-normalise` rules).
   - For references lacking a DOI from GROBID, resolve via Crossref and OpenAlex polite-pool APIs (reusing the battle-tested matching heuristics from v1's `matching_crossref.py` and `doi_check_openalex.py`), recording `doi_source` and computing `match_distance` via normalised Levenshtein distance against Crossref's formatted citation (`citation_distance.py`).

---

## 7. Check Modules (v2.0 Launch + Plugin Contract)

### 7.1 Module 1: `flora_replications`
- **Data source:** Primary lookup via FLoRA API (`https://rep-api.forrt.org/v1/original-lookup`) with local cached CSV fallback (`forrtproject/FReD-data` `output/flora_filtered.csv`, configurable TTL, default 48h).
- **Eligibility & trigger scope:**
  - Notify on **any uncited replication attempt** in FLoRA for a cited original study (**all outcomes**, matching v1 — not limited to failed replications).
  - **Already-cited exclusion:** If the document's reference list already contains a replication DOI `doi_r`, exclude that replication. If *all* replications for an original are already cited, emit no finding; if *some* are cited and others are uncited, emit only the uncited ones and pass `some_replications_cited=True` to the renderer.
  - **Self-replication exclusion (fixes v1 `#69`):** Build `self_dois` from `doc.doi`, `doc.related_dois` (linked version-of-record DOI + all sibling version DOIs + unversioned base DOI). Drop any FLoRA pair where `doi_r` is in `self_dois`. Additionally, add a secondary guard comparing normalised title similarity between `doc.title` and the replication title (e.g. token-set similarity ≥ 0.90) to catch preprints whose published version DOI isn't yet linked in metadata.
- **Metadata attached:** Full APA reference, replication DOI, open-access URL (when available), FLoRA Atlas link (`https://forrt.org/flora-replication-atlas/`), reported outcome label (presented with explicit context/caveats, never as a verdict).

### 7.2 Module 2: `retractions`
Mirrors the exact status-resolution rules already validated in [`forrtproject/forrt-ore`](https://github.com/forrtproject/forrt-ore) (`retractions-updater.ts`):

- **Data source:** Crossref's open Retraction Watch CSV (`https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv?ref_type=heads`), refreshed on a configurable cache TTL (default 24h) into a local indexed SQLite/JSON cache or DB table.
- **Included `RetractionNature` values:** Only `Retraction`, `Expression of concern`, and `Reinstatement`. (`Correction` and blank values are deliberately ignored.)
- **Latest-event-wins resolution per `OriginalPaperDOI`:**
  - Parse `RetractionDate` and select the most recent event per normalised `OriginalPaperDOI`.
  - Tie-break on identical dates by severity: `Retraction (3) > Reinstatement (2) > Expression of concern (1)`.
  - If the winning status is `Reinstatement`, **do not flag** the paper.
  - Select the notice DOI (`RetractionDOI`) from the winning nature's events (preferring a valid non-`unavailable` DOI, most recent); skip if no linkable notice exists.
- **Already-cited & self-reference exclusions:**
  - If the document already cites the notice DOI (`RetractionDOI`), **suppress the finding** (the authors are already citing the retraction/EoC notice).
  - Exclude if `OriginalPaperDOI` or `RetractionDOI` is in `self_dois`.
- **Trigger scope:** Both **Retractions** (`CITED_RETRACTION`) and **Expressions of Concern** (`CITED_EXPRESSION_OF_CONCERN`) are standalone notification triggers, clearly distinguished in wording and visual hierarchy.

### 7.3 Future Check Plugins
Any third-party or future FORRT check (PubPeer comments, Metacheck modules, PreCheck preregistration specificity) implements `CheckModule` and registers under `[project.entry-points."forrt_notify.checks"]`. Enabled modules and per-module trigger toggles are controlled via `config/default.toml`.

---

## 8. Automated Match Gating & Optional Review Queue

Directly addresses v1 issue `#70` (validation **always** runs *before* any notification decision).

```mermaid
flowchart LR
    F["Candidate Finding"] --> C1{"DOI from GROBID\nor exact source?"}
    C1 -- Yes --> PASS["AUTO-PASS\n(confidence = high)"]
    C1 -- No (enriched) --> C2{"match_distance <= auto_pass_max\n(default 0.22)?"}
    C2 -- Yes --> PASS
    C2 -- No --> C3{"match_distance <= review_max\n(default 0.35)?"}
    C3 -- Yes --> Q["REVIEW QUEUE\n(status = pending,\nexpires in TTL days)"]
    C3 -- No --> REJ["AUTO-REJECT\n(logged for audit)"]
    Q -- "CLI approve" --> PASS
    Q -- "CLI reject or TTL expires" --> REJ
```

- **Thresholds (configurable in `config/default.toml`):** Starting defaults calibrated around v1's `0.29` boundary (e.g., `auto_pass_max = 0.22`, `review_max = 0.35`, `review_ttl_days = 14`; refine against v1's validation audit dataset during M1).
- **Zero-bottleneck unattended guarantee:** If nobody checks the review queue, pending items expire automatically after `review_ttl_days` and are marked `expired` (never sent). The pipeline never stalls waiting on a human.
- **Document-level send rule (no double-emailing):**
  - If a document has **≥ 1 auto-passed finding** and **0 pending borderline findings** → eligible to render & dispatch immediately.
  - If a document has **both auto-passed and pending borderline findings** → hold briefly (configurable `mixed_hold_hours`, default `48h`) so a reviewer can optionally adjudicate the borderline items; once the hold expires, dispatch a single email with only the passed/approved findings.
  - If a document has **only pending borderline findings** → do not dispatch unless approved before `review_ttl_days`.
- **CLI review interface:**
  ```bash
  forrt-notify review list [--status pending]
  forrt-notify review show <finding_id>
  forrt-notify review approve <finding_id> [--note "..."]
  forrt-notify review reject <finding_id> [--note "..."]
  forrt-notify review expire   # marks past-TTL items expired
  ```

> **Implementation note (M1, agreed after review):** the gate as built departs from the flow above.
>
> - **No review queue.** Every finding is either passed or dropped. Nothing waits for a human, so the review CLI, `review_max`, `review_ttl_days` and `mixed_hold_hours` do not exist.
> - **Every cited DOI is checked, printed ones included.** The citation is compared with the work Crossref lists under that DOI. A DOI that Crossref has no record of is dropped.
> - **A finding passes if either test holds:**
>   1. `match_distance <= auto_pass_max`, now `0.32` instead of `0.22`; or
>   2. the title is at least `min_title_similarity` (`80`) percent similar, the first author matches and the year is within one.
> - **Notices are always dropped.** If Crossref's record is a correction, erratum, retraction, comment, reply or review of the cited work, the finding is dropped unless the citation itself names that notice. Book reviews are dropped the same way: records in Choice Reviews, records with a book-review heading, and records that list a reviewer before the cited book's author.
> - **Calibration.** On v1's reviewer decisions, this keeps 98 of the 99 approved matches and none of the 8 rejected ones.

---

## 9. Notification Rendering & Responsible Framing

- **Unified message per document:** When a work triggers both FLoRA replication findings and Retraction/EoC findings, render **one combined email** with clearly separated sections:
  1. **Retractions / Expressions of Concern** (if any — placed first given high urgency, distinguishing clearly between formal *Retraction* and *Expression of Concern*, linking directly to the notice DOI).
  2. **Replication attempts in FLoRA** (if any — framed explicitly as additional context rather than a verdict, linking to each replication DOI, OA link where available, and FLoRA Atlas, aligned with UKRI RRI guidelines).
- **Source-aware copy:** Adjust opening wording smoothly by `WorkType` (e.g. *"your PsyArXiv preprint"* vs. *"your Stage 1 Registered Report on PCI Registered Reports"* vs. *"your OSF registration"*).
- **Remove RCT-only language:** Update v1's `email_draft.md` to reflect standing community service operation (UKRI-funded *Making Replications Count* / FORRT Notify) rather than an active randomised trial, while retaining one-click feedback links (*Helpful / Not helpful / Already aware / Report data error*) and clear one-click unsubscribe + privacy notice links.
- **Built-in safe sinks:** `forrt-notify` ships only `DryRunSink` (prints summary) and `JsonFileSink` (writes rendered HTML/plain-text/JSON payloads to disk for inspection). Real recipient resolution, suppression checking, and SMTP/API sending are injected via plugins (implemented in the private `forrt-notify-ops` repo).

---

## 10. Database Schema Outline (SQLAlchemy + Alembic)

All tables work identically on SQLite and PostgreSQL (using portable types + JSON/JSONB):

| Table | Purpose | Key Columns |
|---|---|---|
| `documents` | Canonical work families & ingested versions | `id`, `source`, `source_id` (unique), `work_family_id` (indexed), `work_type`, `provider`, `doi`, `title`, `status`, `published_at`, `ingested_at` |
| `document_artifacts` | Cached file hashes & GROBID TEI paths/refs | `document_id`, `file_sha256`, `tei_ref`, `parsed_at` |
| `references` | Extracted & enriched citations per document | `id`, `document_id`, `ref_index`, `raw_citation`, `doi`, `doi_source`, `match_distance` |
| `findings` | Outputs from all `CheckModule`s | `id`, `document_id`, `check_module`, `category`, `original_doi`, `evidence_doi`, `confidence`, `match_distance`, `gate_status` (`auto_pass`/`pending_review`/`approved`/`rejected`/`expired`), `payload_json`, `expires_at` |
| `notifications` | Audit trail of rendered/dispatched notices (zero raw email PII) | `id`, `work_family_id` (unique where `status='sent'`), `document_id`, `finding_ids_json`, `recipient_policy`, `status` (`dry_run`/`sent`/`suppressed`/`failed`), `provider_msg_id`, `sent_at` |
| `pipeline_runs` | Stage telemetry & lease/lock records | `id`, `stage`, `source`, `started_at`, `finished_at`, `items_processed`, `errors_count`, `meta_json` |
| `sync_state` | High-water marks / cursors per `SourceAdapter` | `source` (PK), `cursor_json`, `updated_at` |

*(Suppression/opt-out tables containing hashed or personal email addresses live in the private `forrt-notify-ops` extension schema / migrations so the core database remains PII-free by default.)*

---

## 11. Anonymised Operational Metrics (UKRI WP2 M6)

Expose `forrt-notify metrics export --since YYYY-MM-DD --format json|csv` outputting aggregate counts with **zero PII**:
- Documents ingested & parsed per source and `WorkType`
- Findings generated by check module, category, and gate outcome (`auto_pass`, `approved`, `rejected`, `expired`)
- Notifications rendered, sent, suppressed, and failed per source
- Optional hook to merge anonymised feedback/opt-out counters from the ops layer

---

## 12. Porting Guide: What to Reuse vs. Drop from v1 (`flora-preprint-notifier`)

| Area | Action | v1 Reference |
|---|---|---|
| Version-family ID & sibling DOI utilities | **Port & clean** | `osf_sync/version_utils.py`, `_build_self_dois` in `flora_screening.py` |
| Crossref + OpenAlex DOI enrichment | **Port & modularise** | `osf_sync/augmentation/matching_crossref.py`, `doi_check_openalex.py` |
| Normalised citation distance check | **Port** | `osf_sync/augmentation/citation_distance.py` |
| FLoRA API + CSV fallback lookup | **Port** | `osf_sync/augmentation/flora_original_lookup.py` |
| Retraction Watch status resolution | **Port from ORE (TS → Python)** | `forrtproject/forrt-ore` `retractions-updater.ts` |
| Email HTML/text template tone & layout | **Adapt for multi-check** | `email_draft.md` |
| PDF author/email extraction & TLD repair | **Move to `forrt-notify-ops`** | `osf_sync/extraction/*`, `osf_sync/email/validation.py` |
| Suppression & Gmail SMTP transport | **Move & harden (fail-closed!) in `forrt-notify-ops`** | `osf_sync/email/suppression.py`, `gmail.py` |
| DynamoDB repos, RCT randomisation, `inbox.py` email-review loop, scratch scripts | **Drop completely** | `osf_sync/dynamo/*`, `author_randomization.py`, `email/inbox.py` |

---

## 13. Engineering & Testing Standards

- **Tooling:** `uv`, `ruff` (lint + format), `mypy` (strict on core models/protocols), `pytest` + `pytest-cov`.
- **Deterministic CI (no live API calls):** All unit and integration tests run against SQLite + recorded fixtures (OSF JSON, PCI feed, TEI XML, Crossref/OpenAlex mocks, FLoRA CSV slice, Retraction Watch CSV slice covering Retraction, EoC, Reinstatement, Correction, tie-breaks, and already-cited notice DOIs).
- **Mandatory regression tests from v1:**
  - Self-replication exclusion (`#69`: preprint citing an original study where the preprint itself or its published version is listed as `doi_r`).
  - Pre-notification gating (`#70`: rejected or expired findings never enter a rendered notification).
  - Double-notification guard (second version `_v2` of an already-notified work family never triggers a duplicate send).
  - Retraction precedence (reinstated paper suppressed; correction ignored; already-cited retraction notice suppressed).
- **Structured logging:** JSON-capable structured logs with `document_id`, `source`, `stage`, and `run_id`; never log recipient email addresses in core logs.

---

## 14. Milestones & Delivery Roadmap

| Milestone | Target | Deliverables |
|---|---|---|
| **M1 — Core Engine & Checks** | Mid–Late Dec 2026 | Repo scaffold, SQLAlchemy/Alembic schema, Docker + GROBID dev stack, `osf_preprints` adapter, parsing/enrichment, `flora_replications` + `retractions` modules, gating + review CLI, unified renderer + `DryRunSink`, full fixture test suite |
| **M2 — Multi-Source & Live Launch** | Jan 2027 | `pci_rr` adapter (Stage 1 RR priority), `psycharchives` adapter (once API confirmed), end-to-end integration with private `forrt-notify-ops`, non-randomised live service operation |
| **M3 — OSF Registries & Partner Hooks** | Feb 2027 | `osf_registries` adapter (registration form + attachment extraction), external check/webhook interface alignment with COS & Metacheck |
| **M4 — Metrics & Community Handover** | Mar 2027 | Anonymised operational metrics export, contributor/plugin documentation, operational handover to FORRT infrastructure |
