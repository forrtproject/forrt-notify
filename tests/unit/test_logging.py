import io
import json
import re
import sys

import structlog

from forrt_notify.logging import configure_logging, get_logger, new_run_id


def test_json_log_line_carries_context(capsys):
    configure_logging(json=True)
    get_logger(run_id="r1", stage="ingest").info("hello")
    err = capsys.readouterr().err.strip()
    record = json.loads(err)
    assert record["event"] == "hello"
    assert record["run_id"] == "r1"
    assert record["stage"] == "ingest"


def test_logs_do_not_touch_stdout(capsys):
    configure_logging(json=False)
    get_logger().info("hi")
    assert capsys.readouterr().out == ""


def test_new_run_id_is_uuid_hex():
    assert re.fullmatch(r"[0-9a-f]{32}", new_run_id())


def _leaky() -> None:
    secret_local = "LOCALVALUE123"  # noqa: F841
    raise RuntimeError("failed with api_key=SECRET")


def _log_leaky() -> None:
    try:
        _leaky()
    except RuntimeError:
        get_logger().exception("boom", error_type="RuntimeError")


def test_json_exception_has_traceback_without_locals_or_secrets(capsys):
    configure_logging(json=True)
    _log_leaky()
    record = json.loads(capsys.readouterr().err.strip())
    assert "Traceback" in record["exception"]
    assert "_leaky" in record["exception"]
    assert "LOCALVALUE123" not in record["exception"]
    assert "SECRET" not in record["exception"]
    assert "api_key=***" in record["exception"]


def test_console_exception_has_traceback_without_locals_or_secrets(capsys):
    configure_logging(json=False)
    _log_leaky()
    err = capsys.readouterr().err
    assert "_leaky" in err
    assert "LOCALVALUE123" not in err
    assert "SECRET" not in err


def test_structlog_formatters_show_no_locals():
    try:
        _leaky()
    except RuntimeError:
        exc_info = sys.exc_info()
    buffer = io.StringIO()
    structlog.dev.plain_traceback(buffer, exc_info)
    event = structlog.processors.format_exc_info(None, "", {"exc_info": exc_info})
    assert "_leaky" in buffer.getvalue()
    assert "LOCALVALUE123" not in buffer.getvalue()
    assert "LOCALVALUE123" not in event["exception"]
