from typer.testing import CliRunner

from forrt_notify.cli import app


def test_cli_help_lists_app_name():
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "forrt-notify" in result.output.lower() or "usage" in result.output.lower()


def test_version_option():
    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert "0.1.0" in result.output


def test_unimplemented_stage_still_exits_2():
    result = CliRunner().invoke(app, ["run", "--stage", "extract"])
    assert result.exit_code == 2
