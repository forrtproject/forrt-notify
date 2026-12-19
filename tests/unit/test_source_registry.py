import httpx
import pytest
import respx
from pydantic import SecretStr

from forrt_notify.config import OsfSettings, Settings
from forrt_notify.sources import open_source
from forrt_notify.sources.base import SourceAdapter


@pytest.mark.parametrize("name", Settings().ingest.sources)
def test_every_enabled_source_opens(name):
    with open_source(name, Settings()) as adapter:
        assert isinstance(adapter, SourceAdapter)
        assert adapter.name == name


def test_unknown_source_lists_available_names():
    with pytest.raises(KeyError, match="osf_preprints"):
        open_source("nope", Settings())


def test_osf_token_is_only_sent_to_osf():
    settings = Settings(osf=OsfSettings(api_token=SecretStr("t0k")))
    with respx.mock as router:
        route = router.get(url__regex=".*").mock(return_value=httpx.Response(404))
        for name, identifier in (
            ("osf_preprints", "abcde_v1"),
            ("psycharchives", "https://doi.org/10.23668/psycharchives.1"),
        ):
            with open_source(name, settings) as adapter:
                assert adapter.fetch_one(identifier) is None
    sent = {c.request.url.host: c.request.headers.get("Authorization") for c in route.calls}
    assert sent == {"api.osf.io": "Bearer t0k", "doi.org": None}
