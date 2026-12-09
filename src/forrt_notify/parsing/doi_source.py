import re

_ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
_ENDERS = " \t\r\n)]}>\"',;"
_CLOSERS = " \t\r\n)]}>\"'"


def _right_boundary_ok(rest: str) -> bool:
    if not rest or rest[0] in _ENDERS:
        return True
    stripped = rest.lstrip(".,;:")
    if len(stripped) == len(rest):
        return False
    return not stripped or stripped[0] in _CLOSERS


def doi_source(doi: str | None, raw_citation: str, *, fallback: str) -> str | None:
    if doi is None:
        return None
    text = _ZERO_WIDTH.sub("", raw_citation).lower()
    pattern = re.compile(r"\s*".join(re.escape(c) for c in doi))
    for m in pattern.finditer(text):
        left_ok = m.start() == 0 or not re.match(r"[a-z0-9.]", text[m.start() - 1])
        if left_ok and _right_boundary_ok(text[m.end() :]):
            return "raw"
    return fallback
