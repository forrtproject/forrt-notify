from forrt_notify.doi import normalize_doi
from forrt_notify.models.schemas import SourceDocument


def self_dois(doc: SourceDocument) -> set[str]:
    normalised = (normalize_doi(value) for value in [doc.doi, *doc.related_dois])
    return {value for value in normalised if value is not None}
