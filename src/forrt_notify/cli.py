from datetime import UTC, datetime
from typing import Any

import typer

from forrt_notify import __version__

app = typer.Typer(name="forrt-notify", no_args_is_help=True)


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


db_app = typer.Typer(help="Database commands.", no_args_is_help=True)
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
    if stage == "parse":
        _run_parse_stage(limit, max_seconds, retry_unsupported)
        return
    if stage == "enrich":
        _run_enrich_stage(limit, max_seconds)
        return
    if stage == "check":
        _run_check_stage(limit, max_seconds)
        return
    if stage == "gate":
        _run_gate_stage(limit, max_seconds)
        return
    if stage == "deliver":
        _run_deliver_stage(limit, max_seconds)
        return
    if stage != "ingest":
        typer.echo("stage not implemented yet", err=True)
        raise typer.Exit(2)

    import dataclasses
    import json

    from forrt_notify.config import load_settings
    from forrt_notify.http import build_client
    from forrt_notify.logging import configure_logging, new_run_id
    from forrt_notify.models.db import make_engine, make_session_factory
    from forrt_notify.sources import load_source
    from forrt_notify.sources.ingest import run_ingest

    settings = load_settings()
    configure_logging(json=settings.log_json)
    token = settings.osf.api_token.get_secret_value() if settings.osf.api_token else None
    session_factory = make_session_factory(make_engine(settings.database_url))
    with build_client(token=token) as client:
        try:
            adapter = load_source(source, client=client, osf=settings.osf, ingest=settings.ingest)
        except KeyError as exc:
            typer.echo(exc.args[0], err=True)
            raise typer.Exit(2) from exc
        try:
            result = run_ingest(
                adapter,
                session_factory,
                start_date=settings.ingest.start_date,
                limit=limit,
                max_seconds=max_seconds,
                run_id=new_run_id(),
            )
        except Exception as exc:
            typer.echo(f"ingest failed: {exc}", err=True)
            raise typer.Exit(1) from exc
    payload = dataclasses.asdict(result)
    payload["cursor"] = result.cursor.isoformat() if result.cursor else None
    typer.echo(json.dumps(payload))
    raise typer.Exit(1 if result.errors else 0)


def _run_parse_stage(limit: int, max_seconds: float | None, retry_unsupported: bool) -> None:
    import dataclasses
    import json
    from pathlib import Path

    import httpx

    from forrt_notify.config import load_settings
    from forrt_notify.http import build_client
    from forrt_notify.logging import configure_logging, new_run_id
    from forrt_notify.models.db import make_engine, make_session_factory
    from forrt_notify.models.schemas import SourceDocument
    from forrt_notify.parsing import GrobidClient, TeiCache, find_soffice
    from forrt_notify.pipeline.parse import run_parse
    from forrt_notify.sources import load_source
    from forrt_notify.sources.base import SourceAdapter

    settings = load_settings()
    configure_logging(json=settings.log_json)
    token = settings.osf.api_token.get_secret_value() if settings.osf.api_token else None
    session_factory = make_session_factory(make_engine(settings.database_url))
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

        try:
            result = run_parse(
                session_factory,
                download_client=download,
                grobid=GrobidClient(
                    grobid_http,
                    settings.grobid_url,
                    timeout_seconds=settings.parsing.grobid_timeout_seconds,
                ),
                cache=TeiCache(Path(settings.parsing.cache_dir)),
                settings=settings.parsing,
                limit=limit,
                max_seconds=max_seconds,
                run_id=new_run_id(),
                soffice_bin=find_soffice(settings.parsing.soffice_bin),
                refetch=refetch,
                retry_unsupported=retry_unsupported,
            )
        except Exception as exc:
            typer.echo(f"parse failed: {exc}", err=True)
            raise typer.Exit(1) from exc
    typer.echo(json.dumps(dataclasses.asdict(result)))
    raise typer.Exit(1 if result.errors else 0)


def _run_enrich_stage(limit: int, max_seconds: float | None) -> None:
    import dataclasses
    import json
    from pathlib import Path

    from forrt_notify.config import load_settings
    from forrt_notify.http import build_client
    from forrt_notify.logging import configure_logging, new_run_id
    from forrt_notify.models.db import make_engine, make_session_factory
    from forrt_notify.parsing import CitationFetcher, CrossrefLookup, OpenAlexLookup, TeiCache
    from forrt_notify.pipeline.enrich import run_enrich

    settings = load_settings()
    configure_logging(json=settings.log_json)
    cfg = settings.enrichment
    session_factory = make_session_factory(make_engine(settings.database_url))

    with build_client(timeout=cfg.timeout_seconds, mailto=cfg.mailto or None) as client:
        try:
            result = run_enrich(
                session_factory,
                lookups=[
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
                ],
                citations=CitationFetcher(
                    client,
                    url_template=cfg.citation_url_template,
                    style=cfg.citation_style,
                    delay_seconds=cfg.request_delay_seconds,
                ),
                cache=TeiCache(Path(settings.parsing.cache_dir)),
                limit=limit,
                max_seconds=max_seconds,
                run_id=new_run_id(),
            )
        except Exception as exc:
            typer.echo(f"enrich failed: {exc}", err=True)
            raise typer.Exit(1) from exc
    typer.echo(json.dumps(dataclasses.asdict(result)))
    raise typer.Exit(1 if result.errors else 0)


def _run_check_stage(limit: int, max_seconds: float | None) -> None:
    import dataclasses
    import json

    from forrt_notify.checks import enabled_checks
    from forrt_notify.config import load_settings
    from forrt_notify.http import build_client
    from forrt_notify.logging import configure_logging, new_run_id
    from forrt_notify.models.db import make_engine, make_session_factory
    from forrt_notify.pipeline.check import run_checks

    settings = load_settings()
    configure_logging(json=settings.log_json)
    session_factory = make_session_factory(make_engine(settings.database_url))

    with build_client(timeout=settings.flora.download_timeout_seconds) as client:
        try:
            result = run_checks(
                session_factory,
                modules=enabled_checks(settings, client=client),
                limit=limit,
                max_seconds=max_seconds,
                run_id=new_run_id(),
            )
        except Exception as exc:
            typer.echo(f"check failed: {exc}", err=True)
            raise typer.Exit(1) from exc
    typer.echo(json.dumps(dataclasses.asdict(result)))
    raise typer.Exit(1 if result.errors else 0)


def _run_gate_stage(limit: int, max_seconds: float | None) -> None:
    import dataclasses
    import json

    from forrt_notify.config import load_settings
    from forrt_notify.logging import configure_logging, new_run_id
    from forrt_notify.models.db import make_engine, make_session_factory
    from forrt_notify.pipeline.gate import run_gate

    settings = load_settings()
    configure_logging(json=settings.log_json)
    session_factory = make_session_factory(make_engine(settings.database_url))
    try:
        result = run_gate(
            session_factory,
            settings=settings.gating,
            limit=limit,
            max_seconds=max_seconds,
            run_id=new_run_id(),
        )
    except Exception as exc:
        typer.echo(f"gate failed: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(dataclasses.asdict(result)))
    raise typer.Exit(1 if result.errors else 0)


def _run_deliver_stage(limit: int, max_seconds: float | None) -> None:
    import dataclasses
    import json

    from forrt_notify.config import load_settings
    from forrt_notify.delivery.base import load_sink
    from forrt_notify.logging import configure_logging, new_run_id
    from forrt_notify.models.db import make_engine, make_session_factory
    from forrt_notify.pipeline.deliver import run_deliver

    settings = load_settings()
    configure_logging(json=settings.log_json)
    session_factory = make_session_factory(make_engine(settings.database_url))
    try:
        result = run_deliver(
            session_factory,
            sink=load_sink(settings.delivery.sink, settings),
            gating=settings.gating,
            notification=settings.notification,
            recipient_policy=settings.delivery.recipient_policy,
            max_attempts=settings.delivery.max_attempts,
            limit=limit,
            max_seconds=max_seconds,
            run_id=new_run_id(),
        )
    except Exception as exc:
        typer.echo(f"deliver failed: {type(exc).__name__}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(json.dumps(dataclasses.asdict(result)))
    raise typer.Exit(1 if result.errors else 0)


review_app = typer.Typer(help="Review queue commands.", no_args_is_help=True)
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
