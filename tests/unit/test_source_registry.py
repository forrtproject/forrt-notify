import httpx
import pytest

from forrt_notify.config import IngestSettings, OsfSettings
from forrt_notify.sources import load_source
from forrt_notify.sources.base import SourceAdapter
from forrt_notify.sources.osf_preprints import OsfPreprintsAdapter


def test_load_source_builds_osf_adapter():
    with httpx.Client() as client:
        adapter = load_source(
            "osf_preprints", client=client, osf=OsfSettings(), ingest=IngestSettings()
        )
    assert isinstance(adapter, OsfPreprintsAdapter)
    assert isinstance(adapter, SourceAdapter)


def test_unknown_source_lists_available_names():
    with pytest.raises(KeyError, match="osf_preprints"):
        load_source("nope")
