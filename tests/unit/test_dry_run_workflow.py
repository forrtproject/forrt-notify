import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "dry-run.yml"


def test_dry_run_workflow_is_safe():
    text = WORKFLOW.read_text()

    assert "DELIVERY__SINK: json_file" in text
    assert "LIVE_SENDING" not in text
    assert "contents: read" in text
    assert "grobid/grobid:0.8.2.1-full" in text
    assert set(re.findall(r"secrets\.(\w+)", text)) == {"OSF_API_TOKEN", "OPENALEX_API_KEY"}


@pytest.mark.parametrize("name", ["Dockerfile", "docker-compose.yml"])
def test_container_files_never_unlock_live_sending(name: str) -> None:
    text = (ROOT / name).read_text()
    assert "LIVE_SENDING" not in text
    assert "DELIVERY__SINK" not in text
