import html
import re
from collections.abc import Callable, Sequence
from dataclasses import asdict
from functools import lru_cache
from importlib import resources

import jinja2
import markdown

from forrt_notify.config import NotificationSettings
from forrt_notify.models.schemas import Finding, RenderedNotification, SourceDocument
from forrt_notify.rendering.context import build_context

_HTML_WRAPPER = """\
<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="font-family: sans-serif; line-height: 1.5; color: #333; max-width: 700px;">
{body}
</body>
</html>
"""

_ESCAPED = frozenset(markdown.Markdown().ESCAPED_CHARS)


def _escape(value: object) -> str:
    collapsed = " ".join(str(value).split())
    return "".join(f"\\{ch}" if ch in _ESCAPED else ch for ch in html.escape(collapsed))


def _identity(value: object) -> str:
    return str(value)


@lru_cache(maxsize=1)
def _template_source() -> str:
    return (
        resources.files("forrt_notify.rendering")
        .joinpath("templates/notification.md.j2")
        .read_text(encoding="utf-8")
    )


def _render_template(context: dict[str, object], md: Callable[[object], str]) -> str:
    env = jinja2.Environment(
        undefined=jinja2.StrictUndefined, autoescape=False, trim_blocks=True, lstrip_blocks=True
    )
    env.filters["md"] = md
    return env.from_string(_template_source()).render(context)


def _md_to_plain(md: str) -> str:
    text = re.sub(r"^## ", "", md, flags=re.MULTILINE)
    text = re.sub(r"^> ?", "", text, flags=re.MULTILINE)
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", text)
    text = re.sub(r"\*{1,3}(.+?)\*{1,3}", r"\1", text)
    text = re.sub(r"<br>\n", "\n", text)
    # Only the template's own wrapper lines; a blanket tag strip would eat untrusted "<script>".
    text = re.sub(
        r'^(?:<div markdown="1" style="font-size: smaller">|</div>)(?:\n|$)',
        "",
        text,
        flags=re.MULTILINE,
    )
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def render(
    doc: SourceDocument, findings: Sequence[Finding], settings: NotificationSettings
) -> RenderedNotification:
    context = build_context(doc, findings, settings)
    values = asdict(context)
    body_markdown = _render_template(values, _escape).strip()
    body_html = _HTML_WRAPPER.format(body=markdown.markdown(body_markdown, extensions=["extra"]))
    body_text = _md_to_plain(_render_template(values, _identity))
    return RenderedNotification(
        source=doc.source,
        source_id=doc.source_id,
        work_family_id=doc.work_family_id,
        work_type=doc.work_type,
        landing_url=doc.landing_url,
        subject=context.subject,
        body_markdown=body_markdown,
        body_html=body_html,
        body_text=body_text,
        findings=list(findings),
    )
