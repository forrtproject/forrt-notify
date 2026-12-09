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
