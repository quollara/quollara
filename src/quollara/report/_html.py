"""The HTML report: one self-contained page, or a fragment for notebooks."""

from __future__ import annotations

from html import escape
from typing import assert_never
from urllib.parse import urlsplit

from quollara.core.result import RunResult, Status
from quollara.report._view import (
    Detail,
    Field,
    ReportView,
    Row,
    Section,
    link_target,
    view,
)

# Only these schemes become links: never javascript:, data:, or the like,
# whatever a source records as its location.
_LINKABLE = ("http", "https", "file")


def to_html(result: RunResult) -> str:
    """Returns the report as one self-contained HTML page.

    The page has its style inline, loads nothing, and runs no JavaScript, so
    it opens offline and can be attached or archived. It shows the same
    facts as the console report, with a card per status. Every value from
    the result is escaped, and only ``http``, ``https``, and ``file``
    locations become links. Light and dark follow the reader's system.

    Example::

        html = qa.report.to_html(result)
        Path("orders-report.html").write_text(html, encoding="utf-8")

    Args:
        result: The run result to report.

    Returns:
        The HTML document.
    """
    page = view(result)
    title = _e(f"{page.suite}: {page.status.upper()} · Quollara report")
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{title}</title>\n"
        f"<style>{_PAGE_CSS}{_REPORT_CSS}</style>\n"
        f"</head>\n<body>\n{_report(page)}\n</body>\n</html>\n"
    )


def fragment(result: RunResult) -> str:
    """Returns the report as an HTML fragment with its own scoped style.

    For notebooks: the style applies only inside the report, and colors
    follow the notebook around it.
    """
    return f"<style>{_REPORT_CSS}</style>\n{_report(view(result))}"


def _report(page: ReportView) -> str:
    # Read top to bottom: the headline, labeled facts, the checks, the run.
    parts = ['<div class="quollara-report">', _header(page), _cards(page)]
    parts += [_section(section) for section in page.sections]
    if page.shared_error is not None:
        parts.append(f'<p class="qa-banner">{_e(page.shared_error)}</p>')
    if page.rows:
        parts.append(f"<section><h2>Checks</h2>\n{_table(page)}</section>")
    parts += [_section(page.run), "</div>"]
    return "\n".join(parts)


def _header(page: ReportView) -> str:
    return f"<header><h1>{_e(page.suite)} {_badge(page.status)}</h1></header>"


def _cards(page: ReportView) -> str:
    cards = "".join(
        f'<li class="qa-card qa-{status.value}"><span class="qa-count">{count}</span>'
        f" {status.upper()}</li>"
        for status, count in page.status_counts.items()
    )
    return f'<ul class="qa-cards" aria-label="Checks by status">{cards}</ul>'


def _section(section: Section) -> str:
    body = "".join(
        f"<dt>{_e(field.label)}</dt><dd>{_value(field)}</dd>"
        for field in section.fields
    )
    return (
        f"<section><h2>{_e(section.title)}</h2>\n"
        f'<dl class="qa-fields">{body}</dl></section>'
    )


def _value(field: Field) -> str:
    match field.kind:
        case "location":
            return _location(field.value)
        case "text":
            return _e(field.value)
        case _:
            assert_never(field.kind)


def _location(location: str) -> str:
    target = link_target(location)
    if target is not None and urlsplit(target).scheme.lower() in _LINKABLE:
        return f'<a href="{_e(target)}">{_e(location)}</a>'
    if target is not None:
        # Storage URIs such as s3:// are places, but browsers cannot open
        # them: shown as code, to copy.
        return f"<code>{_e(location)}</code>"
    return _e(location)


def _table(page: ReportView) -> str:
    numbers = ["Observed", "Expected", "Failing"]
    if page.shows_exported:
        numbers.append("Exported")
    head = '<th scope="col">Status</th><th scope="col">Check</th>' + "".join(
        f'<th scope="col" class="qa-num">{name}</th>' for name in numbers
    )
    body = "\n".join(_row(row, exported=page.shows_exported) for row in page.rows)
    return (
        '<div class="qa-scroll"><table class="qa-checks">\n'
        f"<thead><tr>{head}</tr></thead>\n<tbody>\n{body}\n</tbody>\n</table></div>"
    )


def _row(row: Row, *, exported: bool) -> str:
    numbers = [row.observed, row.expected, row.failing]
    if exported:
        numbers.append(row.exported)
    cells = "".join(f'<td class="qa-num">{_e(number)}</td>' for number in numbers)
    return (
        f'<tr class="qa-{row.status.value}"><td>{_badge(row.status)}</td>'
        f'<td><div class="qa-id">{_e(row.check_id)}</div>'
        f'<div class="qa-description">{_e(row.description)}</div>'
        f"{_detail(row.detail)}</td>{cells}</tr>"
    )


def _detail(detail: Detail | None) -> str:
    if detail is None:
        return ""
    return f'<div class="qa-detail qa-detail-{detail.kind}">{_e(detail.text)}</div>'


def _badge(status: Status) -> str:
    return f'<span class="qa-badge qa-{status.value}">{status.upper()}</span>'


def _e(text: str) -> str:
    return escape(text, quote=True)


# The page's own colors; a notebook's fragment inherits the notebook's.
_PAGE_CSS = """
:root { color-scheme: light dark; }
body { margin: 0; padding: 24px; background: #ffffff; color: #1f2328; }
@media (prefers-color-scheme: dark) {
  body { background: #0d1117; color: #e6edf3; }
}
"""

# Every rule is scoped to the report, so a fragment never restyles the page
# around it. Status words carry the meaning; color only repeats it. Badges
# are white on the status color, readable on any background.
_REPORT_CSS = """
.quollara-report {
  font: 14px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue",
    Arial, sans-serif;
  max-width: 1100px;
}
.quollara-report .qa-passed { --qa-status: #1a7f37; }
.quollara-report .qa-warned { --qa-status: #9a6700; }
.quollara-report .qa-failed { --qa-status: #cf222e; }
.quollara-report .qa-error { --qa-status: #8250df; }
.quollara-report h1 {
  font-size: 1.4em; margin: 0 0 .75em;
  display: flex; flex-wrap: wrap; align-items: center; gap: .5em;
}
.quollara-report .qa-badge {
  display: inline-block; padding: .1em .6em; border-radius: 999px;
  background: var(--qa-status); color: #ffffff;
  font-size: .78rem; font-weight: 600; letter-spacing: .03em;
}
.quollara-report .qa-cards {
  display: flex; flex-wrap: wrap; gap: .75em;
  list-style: none; padding: 0; margin: 0 0 1em;
}
.quollara-report .qa-card {
  min-width: 7em; padding: .5em 1em; border-radius: 6px;
  border: 1px solid color-mix(in srgb, currentColor 25%, transparent);
  border-top: 4px solid var(--qa-status);
}
.quollara-report .qa-count {
  font-size: 1.4em; font-weight: 600; font-variant-numeric: tabular-nums;
}
.quollara-report h2 { font-size: 1.05em; margin: 1.25em 0 .4em; }
.quollara-report .qa-fields {
  display: grid; grid-template-columns: 10em 1fr; gap: .2em 1em; margin: 0;
}
.quollara-report .qa-fields dt {
  color: color-mix(in srgb, currentColor 70%, transparent);
}
.quollara-report .qa-fields dd { margin: 0; overflow-wrap: anywhere; }
.quollara-report a { color: inherit; text-decoration: underline; }
.quollara-report code, .quollara-report .qa-id {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: .92em; overflow-wrap: anywhere;
}
.quollara-report .qa-banner {
  margin: 0 0 1em; padding: .5em 1em; border-left: 4px solid #8250df;
  background: color-mix(in srgb, #8250df 12%, transparent);
}
.quollara-report .qa-scroll { overflow-x: auto; }
.quollara-report table { border-collapse: collapse; width: 100%; }
.quollara-report th, .quollara-report td {
  text-align: left; vertical-align: top; padding: .45em .75em;
  border-bottom: 1px solid color-mix(in srgb, currentColor 18%, transparent);
}
.quollara-report th { font-weight: 600; }
.quollara-report .qa-num {
  text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums;
}
.quollara-report tbody tr.qa-warned,
.quollara-report tbody tr.qa-failed,
.quollara-report tbody tr.qa-error {
  background: color-mix(in srgb, var(--qa-status) 7%, transparent);
}
.quollara-report .qa-id { font-weight: 600; }
.quollara-report .qa-description, .quollara-report .qa-detail {
  overflow-wrap: anywhere;
}
.quollara-report .qa-detail { margin-top: .15em; }
.quollara-report .qa-detail-error {
  padding-left: .5em; border-left: 3px solid #8250df; font-weight: 600;
}
.quollara-report .qa-detail-note { opacity: .75; }
"""
