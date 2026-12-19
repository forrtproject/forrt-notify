from datetime import UTC, datetime

import httpx
import pytest
import respx

from forrt_notify.config import IngestSettings, PsychArchivesSettings
from forrt_notify.http import TransientHTTPError
from forrt_notify.models.schemas import RetiredStatus, WorkType
from forrt_notify.sources.psycharchives import (
    OaiError,
    PsychArchivesAdapter,
    choose_main_file,
    parse_handle,
)

BASE = "https://www.psycharchives.org"
SINCE = datetime(2026, 10, 1, tzinfo=UTC)
PDF = "application/pdf"


def field(path: str, *values: str) -> str:
    inner = "".join(f'<field name="value">{v}</field>' for v in values)
    for name in reversed([*path.split("."), "none"]):
        inner = f'<element name="{name}">{inner}</element>'
    return inner


def record(
    handle: str,
    modified: str = "2026-10-05T10:00:00Z",
    *,
    posted: str = "2026-10-04T09:00:00Z",
    title: str = "A preprint",
    version_of: str | None = None,
    deleted: bool = False,
) -> str:
    status = ' status="deleted"' if deleted else ""
    header = (
        f"<header{status}><identifier>oai:www.psycharchives.org:20.500.12034/{handle}</identifier>"
        f"<datestamp>{modified}</datestamp></header>"
    )
    if deleted:
        return f"<record>{header}</record>"
    core = [
        field("title.alternative", "Ein anderer Titel"),
        field("title", title),
        field("date.accessioned", posted),
        field(
            "identifier.uri",
            f"https://hdl.handle.net/20.500.12034/{handle}",
            f"http://dx.doi.org/10.23668/PsychArchives.{handle}",
        ),
    ]
    if version_of:
        core.append(field("relation.isversionof", version_of))
    return (
        f'<record>{header}<metadata><metadata xmlns="http://www.lyncode.com/xoai">'
        f'<element name="dc">{"".join(core)}</element></metadata></metadata></record>'
    )


def oai(body: str) -> httpx.Response:
    return httpx.Response(
        200,
        text='<?xml version="1.0" encoding="UTF-8"?>'
        f'<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">{body}</OAI-PMH>',
    )


def listing(*records: str, token: str = "") -> httpx.Response:
    end = f"<resumptionToken>{token}</resumptionToken>" if token else ""
    return oai(f"<ListRecords>{''.join(records)}{end}</ListRecords>")


def file(name: str, size: int = 100, mime: str = PDF, bundle: str = "ORIGINAL") -> dict:
    return {"uuid": f"id-{name}", "name": name, "mimeType": mime, "sizeBytes": size} | {
        "bundleName": bundle
    }


@pytest.fixture
def sleeps() -> list[float]:
    return []


@pytest.fixture
def adapter(sleeps):
    with httpx.Client() as client:
        yield PsychArchivesAdapter(
            client, PsychArchivesSettings(), IngestSettings(), sleep=sleeps.append
        )


@pytest.fixture
def api():
    with respx.mock(assert_all_called=False) as router:
        router.get(url__startswith=f"{BASE}/rest/handle/", name="files").mock(
            return_value=httpx.Response(200, json={"bitstreams": [file("paper.pdf")]})
        )
        router.get(f"{BASE}/oai/request", name="oai")
        yield router


def test_document_fields(adapter, api):
    api["oai"].mock(
        return_value=listing(
            record("11899.3", version_of="https://journals.sagepub.com/doi/10.1177/1745691626")
        )
    )
    [doc] = adapter.fetch_since(SINCE, limit=10)
    assert (doc.source, doc.provider, doc.work_type) == (
        "psycharchives",
        "psycharchives",
        WorkType.PREPRINT,
    )
    assert (doc.source_id, doc.work_family_id, doc.version) == (
        "20.500.12034/11899.3",
        "20.500.12034/11899",
        3,
    )
    assert doc.title == "A preprint"
    assert doc.doi == "10.23668/psycharchives.11899.3"
    assert doc.related_dois == ["10.1177/1745691626"]
    assert doc.landing_url == f"{BASE}/handle/20.500.12034/11899.3"
    assert doc.file_url == f"{BASE}/rest/bitstreams/id-paper.pdf/retrieve"
    assert doc.file_mime == PDF
    assert doc.published_at == datetime(2026, 10, 4, 9, tzinfo=UTC)
    assert doc.metadata == {"sync_cursor": "2026-10-05T10:00:00+00:00"}


def test_request_asks_for_changed_preprints_only(adapter, api):
    api["oai"].mock(return_value=listing())
    adapter.fetch_since(SINCE, limit=10)
    assert dict(api["oai"].calls[0].request.url.params) == {
        "verb": "ListRecords",
        "metadataPrefix": "xoai",
        "set": "col_20.500.12034_718",
        "from": "2026-10-01T00:00:00Z",
    }


def test_follows_pages_and_returns_the_oldest_changes_first(adapter, api, sleeps):
    api["oai"].mock(
        side_effect=[
            listing(record("3", "2026-10-09T00:00:00Z"), token="next/100"),
            listing(record("1", "2026-10-07T00:00:00Z"), record("2", "2026-10-08T00:00:00Z")),
        ]
    )
    docs = adapter.fetch_since(SINCE, limit=2)
    assert [d.source_id for d in docs] == ["20.500.12034/1", "20.500.12034/2"]
    assert dict(api["oai"].calls[1].request.url.params) == {
        "verb": "ListRecords",
        "resumptionToken": "next/100",
    }
    assert api["files"].call_count == 2
    assert sleeps == [2.0, 2.0, 2.0]


def test_old_papers_that_were_only_edited_are_left_out(adapter, api):
    api["oai"].mock(return_value=listing(record("1", posted="2023-01-01T00:00:00Z")))
    assert adapter.fetch_since(SINCE, limit=10) == []
    assert not api["files"].called


def test_deleted_records_are_marked_withdrawn(adapter, api):
    api["oai"].mock(return_value=listing(record("7", deleted=True)))
    [doc] = adapter.fetch_since(SINCE, limit=10)
    assert (doc.source_id, doc.retired_as) == ("20.500.12034/7", RetiredStatus.WITHDRAWN)
    assert not api["files"].called


def test_restricted_papers_have_no_file(adapter, api):
    api["oai"].mock(return_value=listing(record("1")))
    api["files"].mock(return_value=httpx.Response(200, json={"bitstreams": []}))
    [doc] = adapter.fetch_since(SINCE, limit=10)
    assert doc.file_url is None


def test_a_failed_file_lookup_keeps_the_paper(adapter, api):
    api["oai"].mock(return_value=listing(record("1")))
    api["files"].mock(return_value=httpx.Response(500))
    [doc] = adapter.fetch_since(SINCE, limit=10)
    assert doc.file_url is None
    with pytest.raises(TransientHTTPError):
        api["oai"].mock(return_value=oai(f"<GetRecord>{record('1')}</GetRecord>"))
        adapter.fetch_one("20.500.12034/1")


def test_a_broken_record_does_not_stop_the_rest(adapter, api):
    broken = record("1").replace('name="accessioned"', 'name="other"')
    api["oai"].mock(return_value=listing(broken, record("2", "2026-10-06T00:00:00Z")))
    assert [d.source_id for d in adapter.fetch_since(SINCE, limit=10)] == ["20.500.12034/2"]


def test_nothing_new_is_not_an_error_but_other_errors_are(adapter, api):
    api["oai"].mock(return_value=oai('<error code="noRecordsMatch">No matches</error>'))
    assert adapter.fetch_since(SINCE, limit=10) == []
    api["oai"].mock(return_value=oai('<error code="badResumptionToken">Expired</error>'))
    with pytest.raises(OaiError, match="badResumptionToken"):
        adapter.fetch_since(SINCE, limit=10)


@pytest.mark.parametrize(
    "identifier",
    [
        "20.500.12034/11899.3",
        "https://hdl.handle.net/20.500.12034/11899.3",
        f"{BASE}/handle/20.500.12034/11899.3",
        "https://doi.org/10.23668/psycharchives.22528",
    ],
)
def test_fetch_one_accepts_handles_links_and_dois(adapter, api, identifier):
    api.get("https://doi.org/10.23668/psycharchives.22528").mock(
        return_value=httpx.Response(
            302, headers={"Location": f"{BASE}/jspui/handle/20.500.12034/11899.3"}
        )
    )
    api["oai"].mock(return_value=oai(f"<GetRecord>{record('11899.3')}</GetRecord>"))
    doc = adapter.fetch_one(identifier)
    assert doc is not None and doc.source_id == "20.500.12034/11899.3"
    assert api["oai"].calls[0].request.url.params["identifier"] == (
        "oai:www.psycharchives.org:20.500.12034/11899.3"
    )


@pytest.mark.parametrize("identifier", ["10.31234/osf.io/abcde", "abcde_v1", "nonsense"])
def test_fetch_one_ignores_other_sources_without_a_request(adapter, api, identifier):
    assert adapter.fetch_one(identifier) is None
    assert not api.calls


@pytest.mark.parametrize(
    "body",
    [
        '<error code="idDoesNotExist">The given id does not exist</error>',
        f"<GetRecord>{record('1', deleted=True)}</GetRecord>",
    ],
    ids=["unknown", "deleted"],
)
def test_fetch_one_returns_none_for_missing_papers(adapter, api, body):
    api["oai"].mock(return_value=oai(body))
    assert adapter.fetch_one("20.500.12034/1") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("20.500.12034/18", ("20.500.12034/18", "20.500.12034/18", 1)),
        ("x:20.500.12034/18.12", ("20.500.12034/18.12", "20.500.12034/18", 12)),
        ("20.500.99999/18", None),
        ("", None),
    ],
)
def test_parse_handle(text, expected):
    assert parse_handle(text) == expected


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ([file("Supplemental Material.pdf", 900), file("Paper.pdf")], "Paper.pdf"),
        ([file("README_x.pdf", 900), file("01_Main Paper.pdf")], "01_Main Paper.pdf"),
        ([file("SI What.pdf", 900), file("MAIN What.pdf")], "MAIN What.pdf"),
        ([file("RR (tracked changes).pdf", 900), file("RR.pdf")], "RR.pdf"),
        ([file("Title Page.pdf", 100), file("Manuscript.pdf", 300)], "Manuscript.pdf"),
        ([file("a.docx", 900, "application/msword"), file("a.pdf")], "a.pdf"),
        ([file("license.txt", bundle="LICENSE"), file("a.pdf")], "a.pdf"),
        ([file("Supplement only.pdf")], "Supplement only.pdf"),
        ([file("license.txt", bundle="LICENSE")], None),
        ([], None),
    ],
)
def test_choose_main_file(files, expected):
    chosen = choose_main_file(files)
    assert (chosen and chosen["name"]) == expected
