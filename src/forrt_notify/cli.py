import signal
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer

from forrt_notify import __version__
from forrt_notify.parsing import Skip

if TYPE_CHECKING:
    import subprocess

app = typer.Typer(name="forrt-notify", no_args_is_help=True, pretty_exceptions_show_locals=False)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"forrt-notify {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False, "--version", callback=_version_callback, is_eager=True, help="Show version and exit."
    ),
) -> None:
    pass


db_app = typer.Typer(
    help="Database commands.", no_args_is_help=True, pretty_exceptions_show_locals=False
)
app.add_typer(db_app, name="db")


@db_app.command("upgrade")
def db_upgrade() -> None:
    from alembic.config import Config

    from alembic import command
    from forrt_notify.config import load_settings

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", load_settings().database_url.replace("%", "%%"))
    command.upgrade(cfg, "head")


@app.command("run")
def run(
    stage: str = typer.Option(..., "--stage", help="Pipeline stage to run."),
    source: str = typer.Option("osf_preprints", "--source", help="Source adapter name."),
    limit: int = typer.Option(500, "--limit", help="Maximum documents to fetch."),
    max_seconds: float | None = typer.Option(None, "--max-seconds", help="Time budget."),
    retry_unsupported: bool = typer.Option(
        False, "--retry-unsupported", help="Parse stage: also retry documents marked unsupported."
    ),
) -> None:
    if stage not in _STAGES:
        typer.echo("stage not implemented yet", err=True)
        raise typer.Exit(2)
    from forrt_notify.logging import new_run_id

    if stage == "ingest":
        _require_source(source)
    run_id = new_run_id()
    with _leased(run_id, max_seconds) as (budget, _renew):
        if stage == "parse":
            _run_parse_stage(limit, budget, retry_unsupported, run_id)
        elif stage == "enrich":
            _run_enrich_stage(limit, budget, run_id)
        elif stage == "check":
            _run_check_stage(limit, budget, run_id)
        elif stage == "gate":
            _run_gate_stage(limit, budget, run_id)
        elif stage == "deliver":
            _run_deliver_stage(limit, budget, run_id)
        else:
            _run_ingest_stage(source, limit, budget, run_id)


_STAGES = ("ingest", "parse", "enrich", "check", "gate", "deliver")


def _require_source(source: str) -> None:
    from forrt_notify.sources import require_source

    try:
        require_source(source)
    except KeyError as exc:
        typer.echo(exc.args[0], err=True)
        raise typer.Exit(2) from exc


@contextmanager
def _leased(run_id: str, max_seconds: float | None) -> Iterator[tuple[float, Callable[[], None]]]:
    from forrt_notify.config import load_settings
    from forrt_notify.pipeline.lease import LeaseHeld, cap_budget, pipeline_lease

    settings = load_settings()
    session_factory = _session_factory(settings)
    ttl = timedelta(minutes=settings.pipeline.lease_ttl_minutes)
    budget = cap_budget(max_seconds, settings.pipeline.lease_ttl_minutes)

    def on_sigterm(signum: int, frame: Any) -> None:
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, on_sigterm)
    try:
        with pipeline_lease(session_factory, holder=run_id, ttl=ttl) as renew:
            yield budget, renew
    except LeaseHeld as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(3) from exc
    finally:
        signal.signal(signal.SIGTERM, previous)


def _session_factory(settings: Any) -> Any:
    from forrt_notify.models.db import make_engine, make_session_factory

    return make_session_factory(make_engine(settings.database_url))


def _finish(result: Any, extra: dict[str, Any] | None = None) -> None:
    import dataclasses
    import json

    payload = dataclasses.asdict(result)
    payload.update(extra or {})
    typer.echo(json.dumps(payload))
    raise typer.Exit(1 if result.errors else 0)


def _ingest_runner(
    settings: Any,
    session_factory: Any,
    source: str,
    limit: int,
    max_seconds: float | None,
    run_id: str,
) -> Any:
    from forrt_notify.http import build_client
    from forrt_notify.sources import load_source
    from forrt_notify.sources.ingest import run_ingest

    token = settings.osf.api_token.get_secret_value() if settings.osf.api_token else None
    with build_client(token=token) as client:
        adapter = load_source(source, client=client, osf=settings.osf, ingest=settings.ingest)
        return run_ingest(
            adapter,
            session_factory,
            start_date=settings.ingest.start_date,
            limit=limit,
            max_seconds=max_seconds,
            run_id=run_id,
        )


def _run_ingest_stage(source: str, limit: int, max_seconds: float | None, run_id: str) -> None:
    from forrt_notify.config import load_settings
    from forrt_notify.logging import configure_logging

    settings = load_settings()
    configure_logging(json=settings.log_json)
    try:
        result = _ingest_runner(
            settings, _session_factory(settings), source, limit, max_seconds, run_id
        )
    except KeyError as exc:
        typer.echo(exc.args[0], err=True)
        raise typer.Exit(2) from exc
    except Exception as exc:
        typer.echo(f"ingest failed: {exc}", err=True)
        raise typer.Exit(1) from exc
    _finish(result, {"cursor": result.cursor.isoformat() if result.cursor else None})


def _build_grobid(settings: Any, http: Any) -> Any:
    from forrt_notify.parsing import GrobidClient

    return GrobidClient(
        http, settings.grobid_url, timeout_seconds=settings.parsing.grobid_timeout_seconds
    )


def _enrichment_client(settings: Any) -> Any:
    from forrt_notify.http import build_client

    cfg = settings.enrichment
    return build_client(timeout=cfg.timeout_seconds, mailto=cfg.mailto or None)


def _build_lookups(settings: Any, client: Any, session_factory: Any = None) -> list[Any]:
    from forrt_notify.parsing import CachedLookup, CrossrefLookup, OpenAlexLookup

    cfg = settings.enrichment
    lookups: list[Any] = [
        CrossrefLookup(
            client,
            api_base=cfg.crossref_api,
            mailto=cfg.mailto,
            rows=cfg.crossref_rows,
            threshold=cfg.crossref_threshold,
            delay_seconds=cfg.request_delay_seconds,
        ),
        OpenAlexLookup(
            client,
            api_base=cfg.openalex_api,
            mailto=cfg.mailto,
            api_key=cfg.openalex_api_key,
            per_page=cfg.openalex_per_page,
            threshold=cfg.openalex_threshold,
            delay_seconds=cfg.request_delay_seconds,
        ),
    ]
    if session_factory is None or not cfg.lookup_cache:
        return lookups
    miss_ttl = timedelta(days=cfg.lookup_cache_miss_days)
    return [CachedLookup(inner, session_factory, miss_ttl=miss_ttl) for inner in lookups]


def _build_citations(settings: Any, client: Any) -> Any:
    from forrt_notify.parsing import CitationFetcher

    cfg = settings.enrichment
    return CitationFetcher(
        client,
        url_template=cfg.citation_url_template,
        style=cfg.citation_style,
        delay_seconds=cfg.request_delay_seconds,
    )


def _check_client(settings: Any) -> Any:
    from forrt_notify.http import build_client

    return build_client(timeout=settings.flora.download_timeout_seconds)


def _enabled_checks(settings: Any, client: Any) -> list[Any]:
    from forrt_notify.checks import enabled_checks

    return enabled_checks(settings, client=client)


def _parse_runner(
    settings: Any,
    session_factory: Any,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    retry_unsupported: bool = False,
    document_ids: Collection[int] | None = None,
) -> Any:
    import httpx

    from forrt_notify.http import build_client
    from forrt_notify.models.schemas import SourceDocument
    from forrt_notify.parsing import TeiCache, find_soffice
    from forrt_notify.pipeline.parse import run_parse
    from forrt_notify.sources import load_source
    from forrt_notify.sources.base import SourceAdapter

    token = settings.osf.api_token.get_secret_value() if settings.osf.api_token else None
    adapters: dict[str, SourceAdapter] = {}

    with (
        build_client(token=token) as osf_client,
        build_client(token=None, timeout=settings.parsing.download_timeout_seconds) as download,
        httpx.Client() as grobid_http,
    ):

        def refetch(source: str, source_id: str) -> SourceDocument | None:
            if source not in adapters:
                adapters[source] = load_source(
                    source, client=osf_client, osf=settings.osf, ingest=settings.ingest
                )
            return adapters[source].fetch_one(source_id)

        return run_parse(
            session_factory,
            download_client=download,
            grobid=_build_grobid(settings, grobid_http),
            cache=TeiCache(Path(settings.parsing.cache_dir)),
            settings=settings.parsing,
            limit=limit,
            max_seconds=max_seconds,
            run_id=run_id,
            soffice_bin=find_soffice(settings.parsing.soffice_bin),
            refetch=refetch,
            retry_unsupported=retry_unsupported,
            document_ids=document_ids,
        )


def _enrich_runner(
    settings: Any,
    session_factory: Any,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    document_ids: Collection[int] | None = None,
) -> Any:
    from forrt_notify.parsing import TeiCache
    from forrt_notify.pipeline.enrich import run_enrich

    with _enrichment_client(settings) as client:
        return run_enrich(
            session_factory,
            lookups=_build_lookups(settings, client, session_factory),
            citations=_build_citations(settings, client),
            cache=TeiCache(Path(settings.parsing.cache_dir)),
            limit=limit,
            max_seconds=max_seconds,
            run_id=run_id,
            document_ids=document_ids,
        )


def _check_runner(
    settings: Any,
    session_factory: Any,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    document_ids: Collection[int] | None = None,
) -> Any:
    from forrt_notify.pipeline.check import run_checks

    with _check_client(settings) as client:
        return run_checks(
            session_factory,
            modules=_enabled_checks(settings, client),
            limit=limit,
            max_seconds=max_seconds,
            run_id=run_id,
            document_ids=document_ids,
        )


def _gate_runner(
    settings: Any,
    session_factory: Any,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    document_ids: Collection[int] | None = None,
) -> Any:
    from forrt_notify.pipeline.gate import run_gate

    return run_gate(
        session_factory,
        settings=settings.gating,
        limit=limit,
        max_seconds=max_seconds,
        run_id=run_id,
        document_ids=document_ids,
    )


def _deliver_runner(
    settings: Any, session_factory: Any, limit: int, max_seconds: float | None, run_id: str
) -> Any:
    from forrt_notify.delivery.base import load_sink
    from forrt_notify.pipeline.deliver import run_deliver

    return run_deliver(
        session_factory,
        sink=load_sink(settings.delivery.sink, settings),
        gating=settings.gating,
        notification=settings.notification,
        recipient_policy=settings.delivery.recipient_policy,
        max_attempts=settings.delivery.max_attempts,
        limit=limit,
        max_seconds=max_seconds,
        run_id=run_id,
    )


def _run_stage(name: str, runner: Any, *args: Any) -> None:
    from forrt_notify.config import load_settings
    from forrt_notify.logging import configure_logging

    settings = load_settings()
    configure_logging(json=settings.log_json)
    try:
        result = runner(settings, _session_factory(settings), *args)
    except Exception as exc:
        detail = type(exc).__name__ if name == "deliver" else str(exc)
        typer.echo(f"{name} failed: {detail}", err=True)
        raise typer.Exit(1) from exc
    _finish(result)


def _run_parse_stage(
    limit: int,
    max_seconds: float | None,
    retry_unsupported: bool,
    run_id: str,
    document_ids: Collection[int] | None = None,
) -> None:
    _run_stage("parse", _parse_runner, limit, max_seconds, run_id, retry_unsupported, document_ids)


def _run_enrich_stage(
    limit: int, max_seconds: float | None, run_id: str, document_ids: Collection[int] | None = None
) -> None:
    _run_stage("enrich", _enrich_runner, limit, max_seconds, run_id, document_ids)


def _run_check_stage(
    limit: int, max_seconds: float | None, run_id: str, document_ids: Collection[int] | None = None
) -> None:
    _run_stage("check", _check_runner, limit, max_seconds, run_id, document_ids)


def _run_gate_stage(
    limit: int, max_seconds: float | None, run_id: str, document_ids: Collection[int] | None = None
) -> None:
    _run_stage("gate", _gate_runner, limit, max_seconds, run_id, document_ids)


def _run_deliver_stage(limit: int, max_seconds: float | None, run_id: str) -> None:
    _run_stage("deliver", _deliver_runner, limit, max_seconds, run_id)


def _plan_retry(session_factory: Any, papers: list[str], stage: str | None) -> dict[str, list[int]]:
    from forrt_notify.models.repositories import DocumentRepo
    from forrt_notify.pipeline.retry import retry_stage, retryable_problem_ids

    with session_factory() as session:
        if stage is not None:
            ids = retryable_problem_ids(session, stage)
            return {stage: ids} if ids else {}
        repo = DocumentRepo(session)
        found = {p: repo.id_by_source_id(p) for p in papers}
        unknown = [p for p, document_id in found.items() if document_id is None]
        if unknown:
            typer.echo(f"unknown paper: {', '.join(unknown)}", err=True)
            raise typer.Exit(2)
        by_stage: dict[str, list[int]] = {}
        for source_id, document_id in found.items():
            assert document_id is not None
            status = repo.status(document_id)
            at = None if status is None else retry_stage(status)
            if at is None:
                typer.echo(f"{source_id} cannot be retried from status {status}", err=True)
                raise typer.Exit(2)
            by_stage.setdefault(at, []).append(document_id)
        return by_stage


def _requeue_ids(session_factory: Any, ids: list[int]) -> None:
    from forrt_notify.pipeline.retry import requeue

    with session_factory.begin() as session:
        for document_id in ids:
            requeue(session, document_id)


@app.command("retry")
def retry_command(
    paper: Annotated[
        list[str] | None, typer.Option("--paper", help="Paper source id to retry (repeatable).")
    ] = None,
    stage: str | None = typer.Option(None, "--stage", help="Retry every paper stuck at a stage."),
) -> None:
    import time

    from forrt_notify.config import load_settings
    from forrt_notify.logging import new_run_id
    from forrt_notify.pipeline.retry import RETRY_STAGES

    papers = paper or []
    if bool(papers) == (stage is not None):
        typer.echo("give exactly one of --paper or --stage", err=True)
        raise typer.Exit(2)
    if stage is not None and stage not in RETRY_STAGES:
        typer.echo(f"stage must be one of: {', '.join(RETRY_STAGES)}", err=True)
        raise typer.Exit(2)
    run_id = new_run_id()
    runners = {
        "parse": lambda ids, left: _run_parse_stage(len(ids), left, False, run_id, ids),
        "enrich": lambda ids, left: _run_enrich_stage(len(ids), left, run_id, ids),
        "check": lambda ids, left: _run_check_stage(len(ids), left, run_id, ids),
        "gate": lambda ids, left: _run_gate_stage(len(ids), left, run_id, ids),
    }
    exit_code = 0
    with _leased(run_id, None) as (budget, renew):
        started = time.monotonic()
        session_factory = _session_factory(load_settings())
        planned = _plan_retry(session_factory, papers, stage)
        for name in RETRY_STAGES:
            if name not in planned:
                continue
            renew()
            _requeue_ids(session_factory, planned[name])
            try:
                runners[name](planned[name], max(budget - (time.monotonic() - started), 0.0))
            except typer.Exit as done:
                exit_code = max(exit_code, done.exit_code or 0)
    raise typer.Exit(exit_code)


@app.command("run-all")
def run_all_command(
    source: str = typer.Option("osf_preprints", "--source", help="Source adapter name."),
    limit: int = typer.Option(500, "--limit", help="Maximum documents per stage."),
    max_seconds: float | None = typer.Option(None, "--max-seconds", help="Time budget."),
) -> None:
    import dataclasses
    import json

    from forrt_notify.config import load_settings
    from forrt_notify.logging import configure_logging, new_run_id
    from forrt_notify.pipeline.run_all import run_all

    settings = load_settings()
    configure_logging(json=settings.log_json)
    run_id = new_run_id()
    _require_source(source)
    session_factory = _session_factory(settings)
    stage_runners = {
        "ingest": lambda lim, rem: _ingest_runner(
            settings, session_factory, source, lim, rem, run_id
        ),
        "parse": lambda lim, rem: _parse_runner(settings, session_factory, lim, rem, run_id),
        "enrich": lambda lim, rem: _enrich_runner(settings, session_factory, lim, rem, run_id),
        "check": lambda lim, rem: _check_runner(settings, session_factory, lim, rem, run_id),
        "gate": lambda lim, rem: _gate_runner(settings, session_factory, lim, rem, run_id),
        "deliver": lambda lim, rem: _deliver_runner(settings, session_factory, lim, rem, run_id),
    }
    with _leased(run_id, max_seconds) as (budget, renew):
        result = run_all(
            stage_runners, limit=limit, max_seconds=budget, run_id=run_id, before_stage=renew
        )
    typer.echo(json.dumps(dataclasses.asdict(result)))
    raise typer.Exit(1 if result.errors else 0)


@app.command("check-one")
def check_one_command(
    doi: str | None = typer.Option(None, "--doi", help="OSF preprint DOI, URL or id."),
    pdf: str | None = typer.Option(None, "--pdf", help="Local document to check."),
    output_format: str = typer.Option("json", "--format", help="Output format."),
) -> None:
    import json
    import tempfile
    from contextlib import ExitStack

    import httpx

    from forrt_notify.config import load_settings
    from forrt_notify.http import build_client
    from forrt_notify.logging import configure_logging
    from forrt_notify.parsing import find_soffice, prepare_file, prepare_local_file
    from forrt_notify.pipeline.check_one import check_one, local_document
    from forrt_notify.sources import load_source

    if (doi is None) == (pdf is None):
        typer.echo("give exactly one of --doi or --pdf", err=True)
        raise typer.Exit(2)
    if output_format != "json":
        typer.echo(f"unsupported format: {output_format}", err=True)
        raise typer.Exit(2)
    if pdf is not None and not Path(pdf).is_file():
        typer.echo(f"no such file: {pdf}", err=True)
        raise typer.Exit(2)

    settings = load_settings()
    configure_logging(json=settings.log_json)
    token = settings.osf.api_token.get_secret_value() if settings.osf.api_token else None
    soffice_bin = find_soffice(settings.parsing.soffice_bin)
    with ExitStack() as stack:
        workdir = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="forrt_check_one_")))
        try:
            if pdf is not None:
                document = local_document(Path(pdf))
                prepared = prepare_local_file(
                    Path(pdf), workdir, settings.parsing, soffice_bin=soffice_bin
                )
            else:
                assert doi is not None
                osf_client = stack.enter_context(build_client(token=token))
                adapter = load_source(
                    "osf_preprints", client=osf_client, osf=settings.osf, ingest=settings.ingest
                )
                found = adapter.fetch_one(doi)
                if found is None:
                    typer.echo("not found or unsupported identifier", err=True)
                    raise typer.Exit(2)
                document = found
                if document.file_url is None:
                    prepared = Skip("no_file")
                else:
                    download = stack.enter_context(
                        build_client(token=None, timeout=settings.parsing.download_timeout_seconds)
                    )
                    prepared = prepare_file(
                        download,
                        document.file_url,
                        workdir,
                        settings.parsing,
                        soffice_bin=soffice_bin,
                    )
            grobid_http = stack.enter_context(httpx.Client())
            enrich_client = stack.enter_context(_enrichment_client(settings))
            checks_client = stack.enter_context(_check_client(settings))
            result = check_one(
                document,
                prepared,
                grobid=_build_grobid(settings, grobid_http),
                lookups=_build_lookups(settings, enrich_client),
                citations=_build_citations(settings, enrich_client),
                modules=_enabled_checks(settings, checks_client),
                gating=settings.gating,
            )
        except typer.Exit:
            raise
        except Exception as exc:
            typer.echo(f"check-one failed: {exc}", err=True)
            raise typer.Exit(1) from exc
    typer.echo(json.dumps(result.to_json(), indent=2, default=str))


review_app = typer.Typer(
    help="Review queue commands.", no_args_is_help=True, pretty_exceptions_show_locals=False
)
app.add_typer(review_app, name="review")

_STATUS_ALIASES = {"pending": "pending_review"}
_PAST = {"approve": "approved", "reject": "rejected"}


def _review_session_factory() -> Any:
    from forrt_notify.config import load_settings
    from forrt_notify.models.db import make_engine, make_session_factory

    return make_session_factory(make_engine(load_settings().database_url))


def _iso(value: datetime | None) -> str:
    return value.isoformat() if value else "-"


@review_app.command("list")
def review_list(
    status: str = typer.Option("pending", "--status", help="Gate status to list."),
    limit: int = typer.Option(100, "--limit"),
) -> None:
    from forrt_notify.gating import GateStatus
    from forrt_notify.gating.review_queue import ReviewQueue

    try:
        gate_status = GateStatus(_STATUS_ALIASES.get(status, status))
    except ValueError as exc:
        typer.echo(f"unknown status: {status}", err=True)
        raise typer.Exit(2) from exc
    with _review_session_factory().begin() as session:
        items = ReviewQueue(session).list(gate_status, limit=limit, now=datetime.now(UTC))
    if not items:
        typer.echo("no findings")
        return
    for item in items:
        distance = "-" if item.match_distance is None else f"{item.match_distance:.3f}"
        typer.echo(
            "\t".join(
                [
                    str(item.finding_id),
                    item.source_id,
                    item.check_module,
                    item.category,
                    item.original_doi or "-",
                    item.doi_source or "-",
                    distance,
                    _iso(item.expires_at),
                ]
            )
        )


@review_app.command("show")
def review_show(finding_id: int) -> None:
    import dataclasses
    import json

    from forrt_notify.gating.review_queue import ReviewError, ReviewQueue

    with _review_session_factory().begin() as session:
        try:
            detail = ReviewQueue(session).show(finding_id, now=datetime.now(UTC))
        except ReviewError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc
    typer.echo(json.dumps(dataclasses.asdict(detail), indent=2, default=lambda v: v.isoformat()))


def _decide(finding_id: int, action: str, note: str | None) -> None:
    from forrt_notify.gating.review_queue import ReviewError, ReviewQueue

    error: str | None = None
    with _review_session_factory().begin() as session:
        try:
            getattr(ReviewQueue(session), action)(finding_id, now=datetime.now(UTC), note=note)
        except ReviewError as exc:
            error = str(exc)
    if error is not None:
        typer.echo(error, err=True)
        raise typer.Exit(1)
    typer.echo(f"finding {finding_id} {_PAST[action]}")


@review_app.command("approve")
def review_approve(
    finding_id: int, note: str | None = typer.Option(None, "--note", help="Reviewer note.")
) -> None:
    _decide(finding_id, "approve", note)


@review_app.command("reject")
def review_reject(
    finding_id: int, note: str | None = typer.Option(None, "--note", help="Reviewer note.")
) -> None:
    _decide(finding_id, "reject", note)


@review_app.command("expire")
def review_expire() -> None:
    from forrt_notify.gating.review_queue import ReviewQueue

    with _review_session_factory().begin() as session:
        count = ReviewQueue(session).expire(now=datetime.now(UTC))
    typer.echo(f"expired {count}")


def _launch_cli(args: list[str]) -> "subprocess.Popen[bytes]":
    import subprocess
    import sys
    import tempfile

    log_path = Path(tempfile.gettempdir()) / "forrt-notify-retry.log"
    with log_path.open("ab") as log:
        return subprocess.Popen(
            [sys.executable, "-m", "forrt_notify", *args],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
        )


_LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
_LOCAL_ALLOWED_HOSTS = ("127.0.0.1", "localhost", "[::1]", "::1")


@app.command("dashboard")
def dashboard_command(
    host: str = typer.Option("127.0.0.1", "--host", help="Interface to bind."),
    port: int = typer.Option(8765, "--port", help="Port to listen on."),
    read_only: bool = typer.Option(False, "--read-only", help="Disable retry and review actions."),
) -> None:
    try:
        import uvicorn

        from forrt_notify import dashboard as dashboard_pkg
        from forrt_notify.dashboard.api import create_app
    except ImportError:
        typer.echo(
            "The dashboard needs the optional extra: uv sync --extra dashboard "
            "(or pip install 'forrt-notify[dashboard]')"
        )
        raise typer.Exit(1) from None
    from sqlalchemy.exc import ArgumentError

    from forrt_notify.config import load_settings
    from forrt_notify.models.db import database_label, make_engine, make_readonly_engine

    settings = load_settings()
    url = settings.database_url
    try:
        engine = make_readonly_engine(url)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(str(exc))
        raise typer.Exit(1) from None
    except ArgumentError:
        typer.echo("Invalid DATABASE_URL")
        raise typer.Exit(1) from None
    except ImportError as exc:
        typer.echo(f"Database driver not installed: {exc.name}")
        raise typer.Exit(1) from None
    if host not in _LOCAL_HOSTS:
        typer.echo(
            f"Warning: the dashboard has no authentication; binding to {host} "
            "exposes it to your network.",
            err=True,
        )
    static_dir = dashboard_pkg.STATIC_DIR
    if not (static_dir / "index.html").is_file():
        typer.echo(
            'Frontend not built: run "npm ci && npm run build" in dashboard/. Serving the API only.'
        )
    local = host in _LOCAL_HOSTS
    actions = local and not read_only
    web = create_app(
        engine,
        database=database_label(url),
        static_dir=static_dir,
        allowed_hosts=list(_LOCAL_ALLOWED_HOSTS) if local else None,
        write_engine=make_engine(url) if actions else None,
        launcher=_launch_cli if actions else None,
        max_file_mb=settings.parsing.max_file_mb,
    )
    shown = f"[{host}]" if ":" in host else host
    typer.echo(f"Dashboard: http://{shown}:{port}")
    uvicorn.run(web, host=host, port=port, log_level="warning")


@app.command("calibrate")
def calibrate_command(
    labels_file: Path,
    label_column: str = typer.Option("correct", "--label-column", help="Column holding the label."),
    max_wrong_rate: float = typer.Option(0.0, "--max-wrong-rate", min=0, max=1),
    max_lost_rate: float = typer.Option(0.05, "--max-lost-rate", min=0, max=1),
) -> None:
    import csv
    import json
    from dataclasses import asdict

    from forrt_notify.config import load_settings
    from forrt_notify.gating.calibration import evaluate, load_labels, suggest

    try:
        labels = load_labels(labels_file, label_column=label_column)
    except (ValueError, OSError, csv.Error) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    if not labels:
        typer.echo(f"No labelled rows in {labels_file}", err=True)
        raise typer.Exit(1)
    gating = load_settings().gating
    auto_pass_max, review_max = suggest(
        labels, max_wrong_rate=max_wrong_rate, max_lost_rate=max_lost_rate
    )
    payload = {
        "rows": len(labels),
        "current": asdict(
            evaluate(labels, auto_pass_max=gating.auto_pass_max, review_max=gating.review_max)
        ),
        "suggested": {
            "auto_pass_max": auto_pass_max,
            "review_max": review_max,
            "report": asdict(evaluate(labels, auto_pass_max=auto_pass_max, review_max=review_max)),
        },
    }
    typer.echo(json.dumps(payload, indent=2))
