import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import structlog.testing

from forrt_notify.config import IngestSettings, OsfSettings
from forrt_notify.http import TransientHTTPError
from forrt_notify.models.schemas import RetiredStatus, WorkType
from forrt_notify.sources.osf_preprints import OsfPreprintsAdapter

FIXTURES = Path(__file__).parent.parent / "fixtures" / "osf"
API = "https://api.osf.io/v2"
PAGE1_LAST_MODIFIED = "2026-12-08T21:00:00+00:00"
SINCE = datetime(2026, 10, 1, tzinfo=UTC)


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / name).read_text())
    return data


@pytest.fixture
def sleeps() -> list[float]:
    return []


@pytest.fixture
def adapter(sleeps: list[float]):
    with httpx.Client() as client:
        yield OsfPreprintsAdapter(client, OsfSettings(), IngestSettings(), sleep=sleeps.append)


@pytest.fixture
def osf_api():
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{API}/preprints/", params={"page": "2"}, name="next_link").mock(
            return_value=httpx.Response(200, json=load("preprints_page2.json"))
        )
        router.get(
            f"{API}/preprints/",
            params={"filter[date_modified][gte]": PAGE1_LAST_MODIFIED},
            name="page2",
        ).mock(return_value=httpx.Response(200, json=load("preprints_page2.json")))
        router.get(f"{API}/preprints/", name="page1").mock(
            return_value=httpx.Response(200, json=load("preprints_page1.json"))
        )
        router.get(f"{API}/files/filea0000000000000000001/", name="file_a").mock(
            return_value=httpx.Response(200, json=load("file_filea0000000000000000001.json"))
        )
        router.get(f"{API}/files/fileb0000000000000000002/").mock(
            return_value=httpx.Response(200, json=load("file_fileb0000000000000000002.json"))
        )
        router.get(f"{API}/preprints/5b8xu_v2/").mock(
            return_value=httpx.Response(200, json=load("preprint_single.json"))
        )
        yield router


def test_fetch_since_skips_excluded_provider_and_missing_date(adapter, osf_api):
    docs = adapter.fetch_since(SINCE, limit=50)
    assert sorted(d.source_id for d in docs) == ["5b8xu_v2", "6nruf_v1", "nofil_v1"]


def test_first_request_carries_filters(adapter, osf_api):
    adapter.fetch_since(SINCE, limit=50)
    params = osf_api.calls[0].request.url.params
    assert params["filter[date_modified][gte]"] == SINCE.isoformat()
    assert params["filter[date_published][gte]"] == "2026-09-17"
    assert params["filter[is_published]"] == "true"
    assert params["sort"] == "date_modified"
    assert params["page[size]"] == "100"


def test_documents_follow_date_modified_order_not_date_published(adapter, osf_api):
    docs = adapter.fetch_since(SINCE, limit=50)
    assert [d.source_id for d in docs] == ["6nruf_v1", "5b8xu_v2", "nofil_v1"]
    cursors = [d.metadata["sync_cursor"] for d in docs]
    assert cursors == sorted(cursors)
    assert [d.published_at for d in docs] != sorted(d.published_at for d in docs)


def test_record_without_date_modified_is_skipped(adapter, osf_api):
    page = load("preprints_page1.json")
    del page["data"][0]["attributes"]["date_modified"]
    osf_api["page1"].mock(return_value=httpx.Response(200, json=page))
    docs = adapter.fetch_since(SINCE, limit=50)
    assert "6nruf_v1" not in [d.source_id for d in docs]


def test_versioned_record_with_vor(adapter, osf_api):
    docs = {d.source_id: d for d in adapter.fetch_since(SINCE, limit=50)}
    v2 = docs["5b8xu_v2"]
    assert v2.work_family_id == "5b8xu"
    assert v2.version == 2
    assert v2.source == "osf_preprints"
    assert v2.work_type is WorkType.PREPRINT
    assert v2.provider == "socarxiv"
    assert v2.doi == "10.31235/osf.io/5b8xu_v2"
    assert "10.1234/example.vor" in v2.related_dois
    assert v2.landing_url == "https://osf.io/preprints/socarxiv/5b8xu_v2/"
    assert v2.published_at.tzinfo is not None
    assert v2.metadata["sync_cursor"] == "2026-12-08T20:58:36.641531+00:00"
    assert set(v2.metadata) == {
        "sync_cursor",
        "date_created",
        "date_withdrawn",
        "is_latest_version",
        "is_published",
    }
    assert v2.file_url == "https://osf.io/download/fileb0000000000000000002/"
    assert v2.file_mime.endswith("wordprocessingml.document")


def test_unversioned_record_and_missing_primary_file(adapter, osf_api):
    docs = {d.source_id: d for d in adapter.fetch_since(SINCE, limit=50)}
    assert docs["6nruf_v1"].version == 1
    assert docs["nofil_v1"].file_url is None
    assert docs["nofil_v1"].file_mime is None


def test_file_mime_falls_back_to_filename(adapter, osf_api):
    docs = {d.source_id: d for d in adapter.fetch_since(SINCE, limit=50)}
    assert docs["6nruf_v1"].file_mime == "application/pdf"


def test_primary_file_404_gives_none(adapter, osf_api):
    osf_api["file_a"].mock(return_value=httpx.Response(404))
    docs = {d.source_id: d for d in adapter.fetch_since(SINCE, limit=50)}
    assert docs["6nruf_v1"].file_url is None
    assert docs["6nruf_v1"].file_mime is None


def test_limit_stops_before_page_two(adapter, osf_api):
    docs = adapter.fetch_since(SINCE, limit=1)
    assert len(docs) == 1
    assert not osf_api["page2"].called
    assert not osf_api["next_link"].called


def test_every_request_but_the_first_is_paced(adapter, osf_api, sleeps):
    adapter.fetch_since(SINCE, limit=50)
    requests = osf_api.calls.call_count
    assert requests > 2
    assert sleeps == [OsfSettings().request_delay_seconds] * (requests - 1)


def test_primary_file_request_is_preceded_by_pacing_sleep(osf_api):
    events: list[str] = []
    osf_api["file_a"].mock(
        side_effect=lambda request: (
            events.append("file"),
            httpx.Response(200, json=load("file_filea0000000000000000001.json")),
        )[1]
    )
    with httpx.Client() as client:
        adapter = OsfPreprintsAdapter(
            client, OsfSettings(), IngestSettings(), sleep=lambda _: events.append("sleep")
        )
        adapter.fetch_since(SINCE, limit=50)
    index = events.index("file")
    assert index > 0
    assert events[index - 1] == "sleep"


def test_second_request_uses_last_date_modified_keyset(adapter, osf_api):
    adapter.fetch_since(SINCE, limit=50)
    listing = [c.request for c in osf_api.calls if c.request.url.path.endswith("/preprints/")]
    assert len(listing) == 2
    second = listing[1].url.params
    assert second["filter[date_modified][gte]"] == PAGE1_LAST_MODIFIED
    assert second["filter[date_published][gte]"] == "2026-09-17"
    assert second["filter[is_published]"] == "true"
    assert second["sort"] == "date_modified"
    assert second["page[size]"] == "100"
    assert osf_api["page2"].call_count == 1
    assert not osf_api["next_link"].called


def test_duplicate_ids_across_pages_are_dropped(adapter, osf_api):
    page2 = load("preprints_page2.json")
    page2["data"].insert(0, load("preprints_page1.json")["data"][-1])
    osf_api["page2"].mock(return_value=httpx.Response(200, json=page2))
    docs = adapter.fetch_since(SINCE, limit=50)
    ids = [d.source_id for d in docs]
    assert len(ids) == len(set(ids)) == 3


def test_page_with_single_timestamp_follows_links_next(adapter, osf_api):
    page1 = load("preprints_page1.json")
    for record in page1["data"]:
        record["attributes"]["date_modified"] = "2026-12-08T10:00:00.000000"
    osf_api["page1"].mock(return_value=httpx.Response(200, json=page1))
    docs = adapter.fetch_since(SINCE, limit=50)
    assert osf_api["next_link"].call_count == 1
    assert not osf_api["page2"].called
    assert len(docs) == 3


def test_page_returning_only_seen_records_stops(adapter, osf_api):
    page2 = load("preprints_page2.json")
    page2["links"]["next"] = f"{API}/preprints/?page=3"
    osf_api["page2"].mock(return_value=httpx.Response(200, json=page2))
    adapter.fetch_since(SINCE, limit=50)
    assert osf_api["page2"].call_count == 1


def _null_provider(page):
    page["data"][0]["relationships"]["provider"]["data"] = None


def _null_title(page):
    page["data"][0]["attributes"]["title"] = None


def _null_html_link(page):
    page["data"][0]["links"]["html"] = None


@pytest.mark.parametrize("mutate", [_null_provider, _null_title, _null_html_link])
def test_explicit_nulls_do_not_drop_other_records(adapter, osf_api, mutate):
    page = load("preprints_page1.json")
    mutate(page)
    osf_api["page1"].mock(return_value=httpx.Response(200, json=page))
    docs = {d.source_id: d for d in adapter.fetch_since(SINCE, limit=50)}
    assert {"5b8xu_v2", "nofil_v1"} <= set(docs)
    if mutate is _null_title:
        assert docs["6nruf_v1"].title == ""
    if mutate is _null_html_link:
        assert docs["6nruf_v1"].landing_url == ""


def test_record_raising_during_mapping_is_skipped_and_counted(adapter, osf_api, monkeypatch):
    real = adapter._to_document

    def flaky(record):
        if record["id"] == "5b8xu_v2":
            raise ValueError("boom")
        return real(record)

    monkeypatch.setattr(adapter, "_to_document", flaky)
    with structlog.testing.capture_logs() as logs:
        docs = adapter.fetch_since(SINCE, limit=50)
    assert sorted(d.source_id for d in docs) == ["6nruf_v1", "nofil_v1"]
    done = next(e for e in logs if e["event"] == "osf_fetch_done")
    assert done["skipped"] == 1
    skipped = next(e for e in logs if e["event"] == "osf_record_skipped")
    assert skipped["source_id"] == "5b8xu_v2"


@pytest.mark.parametrize("status", [403, 410])
def test_primary_file_4xx_gives_none_and_keeps_others(adapter, osf_api, status):
    osf_api["file_a"].mock(return_value=httpx.Response(status))
    docs = {d.source_id: d for d in adapter.fetch_since(SINCE, limit=50)}
    assert docs["6nruf_v1"].file_url is None
    assert docs["6nruf_v1"].file_mime is None
    assert docs["5b8xu_v2"].file_url is not None
    assert len(docs) == 3


def test_primary_file_persistent_5xx_gives_none_and_keeps_others(adapter, osf_api):
    osf_api["file_a"].mock(return_value=httpx.Response(500))
    docs = {d.source_id: d for d in adapter.fetch_since(SINCE, limit=50)}
    assert docs["6nruf_v1"].file_url is None
    assert docs["6nruf_v1"].file_mime is None
    assert docs["5b8xu_v2"].file_url is not None
    assert len(docs) == 3


def test_429_on_page_two_is_retried(adapter, osf_api, sleeps):
    osf_api["page2"].mock(
        side_effect=[httpx.Response(429), httpx.Response(200, json=load("preprints_page2.json"))]
    )
    docs = adapter.fetch_since(SINCE, limit=50)
    assert len(docs) == 3
    assert 2 in sleeps


@pytest.mark.parametrize(
    "identifier",
    [
        "5b8xu_v2",
        "10.31235/osf.io/5b8xu_v2",
        "https://doi.org/10.31235/osf.io/5b8xu_v2",
        "https://osf.io/5b8xu_v2",
        "https://osf.io/preprints/socarxiv/5b8xu_v2/",
    ],
)
def test_fetch_one_accepts_ids_dois_and_urls(adapter, osf_api, identifier):
    doc = adapter.fetch_one(identifier)
    assert doc is not None
    assert doc.source_id == "5b8xu_v2"


@respx.mock
def test_fetch_one_vor_doi_uses_doi_filter(adapter):
    route = respx.get(f"{API}/preprints/", params={"filter[doi]": "10.1234/example.vor"}).mock(
        return_value=httpx.Response(200, json={"data": [load("preprint_single.json")["data"]]})
    )
    respx.get(f"{API}/files/fileb0000000000000000002/").mock(
        return_value=httpx.Response(200, json=load("file_fileb0000000000000000002.json"))
    )
    doc = adapter.fetch_one("https://doi.org/10.1234/example.vor")
    assert route.called
    assert doc is not None
    assert doc.source_id == "5b8xu_v2"


def test_fetch_one_404_returns_none(adapter, osf_api):
    osf_api.get(f"{API}/preprints/missing/").mock(return_value=httpx.Response(404))
    assert adapter.fetch_one("https://osf.io/missing") is None


def test_fetch_one_propagates_transient_primary_file_failure(adapter, osf_api):
    osf_api.get(f"{API}/files/fileb0000000000000000002/").mock(return_value=httpx.Response(500))
    with pytest.raises(TransientHTTPError):
        adapter.fetch_one("5b8xu_v2")


def test_fetch_one_primary_file_4xx_still_gives_no_file(adapter, osf_api):
    osf_api.get(f"{API}/files/fileb0000000000000000002/").mock(return_value=httpx.Response(403))
    doc = adapter.fetch_one("5b8xu_v2")
    assert doc is not None
    assert doc.file_url is None


def _mark_first(osf_api, **attributes) -> None:
    page = load("preprints_page1.json")
    page["data"][0]["attributes"].update(attributes)
    osf_api["page1"].mock(return_value=httpx.Response(200, json=page))


@pytest.mark.parametrize(
    ("attributes", "expected"),
    [
        ({"is_latest_version": False}, RetiredStatus.OLD_VERSION),
        ({"date_withdrawn": "2026-12-01T00:00:00"}, RetiredStatus.WITHDRAWN),
        (
            {"date_withdrawn": "2026-12-01T00:00:00", "is_latest_version": False},
            RetiredStatus.WITHDRAWN,
        ),
        ({"is_latest_version": None}, None),
    ],
)
def test_withdrawn_and_old_versions_are_marked(adapter, osf_api, attributes, expected):
    _mark_first(osf_api, **attributes)
    docs = {d.source_id: d for d in adapter.fetch_since(SINCE, limit=50)}
    assert docs["6nruf_v1"].retired_as is expected
    assert osf_api["file_a"].called is (expected is None)


def test_fetch_one_still_gets_the_file_of_an_old_version(adapter, osf_api):
    record = load("preprint_single.json")
    record["data"]["attributes"]["is_latest_version"] = False
    osf_api.get(f"{API}/preprints/5b8xu_v2/").mock(return_value=httpx.Response(200, json=record))
    doc = adapter.fetch_one("5b8xu_v2")
    assert doc is not None
    assert doc.file_url is not None


def test_fetch_one_returns_none_for_a_doi_osf_rejects(adapter):
    with respx.mock as router:
        router.get(f"{API}/preprints/").mock(return_value=httpx.Response(400))
        assert adapter.fetch_one("10.23668/psycharchives.22511") is None
