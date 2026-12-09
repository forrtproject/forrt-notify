import json
import re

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
