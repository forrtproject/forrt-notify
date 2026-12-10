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
