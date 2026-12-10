import re

from forrt_notify.doi import normalize_doi

_VERSION_RE = re.compile(r"^(.+)_v(\d+)$")
_OSF_DOI_RE = re.compile(r"^(?P<prefix>10\.\d+/osf\.io/)(?P<id>[a-z0-9]+(?:_v\d+)?)$")


def parse_version(osf_id: str) -> tuple[str, int | None]:
    m = _VERSION_RE.match(osf_id)
    if m:
        return m.group(1), int(m.group(2))
    return osf_id, None


def base_id(osf_id: str) -> str:
    return parse_version(osf_id)[0]


def sibling_ids(osf_id: str, max_version: int = 30) -> list[str]:
    base, ver = parse_version(osf_id)
    if ver is None:
        return []
    return [f"{base}_v{n}" for n in range(1, max_version + 1) if n != ver]


def related_dois(preprint_doi: str | None, vor_doi: str | None, max_version: int = 30) -> list[str]:
    own = normalize_doi(preprint_doi)
    out: set[str] = set()
    vor = normalize_doi(vor_doi)
    if vor:
        out.add(vor)
    m = _OSF_DOI_RE.match(own) if own else None
    if m:
        prefix, variant = m.group("prefix"), m.group("id")
        base = base_id(variant)
        candidates = {base, variant, *sibling_ids(variant, max_version)}
        # Unversioned records may be registered elsewhere under _vN forms.
        if base == variant:
            candidates.update(f"{base}_v{n}" for n in range(1, max_version + 1))
        for cid in candidates:
            d = normalize_doi(prefix + cid)
            if d:
                out.add(d)
    out.discard(own or "")
    return sorted(out)
