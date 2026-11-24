"""Runs the code in the README and the user guide, as a reader would.

Each page's Python blocks run in order, in one namespace, so a block can use
what an earlier one defined, and in an empty working folder. A block right
after ``<!-- skip: reason -->`` does not run; the reason says what it needs,
such as a cloud account. A ``text`` block right after a Python block is that
block's output and must match what it prints, apart from run IDs, times,
durations and the Quollara version, and the report's "Read completed" line,
which is shown only when the read ends in a later second than it started.
After ``<!-- excerpt -->`` the text block is part of the output: each of its
lines must appear, in order. A page that holds ``<!-- live -->`` reads data
over the network, and runs only with ``--live``.
"""

import contextlib
import io
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

_ROOT = Path(__file__).parents[1]
_PAGES = sorted([_ROOT / "README.md", *(_ROOT / "docs").rglob("*.md")])

_FENCE = re.compile(r"^```(\S*)\s*$")
_LINK = re.compile(r"\]\(([^)\s]+)\)")
_HEADING = re.compile(r"^#+ (.+)$", re.MULTILINE)
_SKIP = re.compile(r"^<!-- skip: (.+) -->$")
_EXCERPT = "<!-- excerpt -->"
_LIVE = "<!-- live -->"
# A report line that is there or not depending on how long the read took.
_SOMETIMES = re.compile(r"^\s*Read completed\s")

# What changes from one run to the next, and nothing else.
_VARIES = (
    (re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"), "<run id>"),
    (
        re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?([+-]\d{2}:\d{2}|Z)?"),
        "<time>",
    ),
    (re.compile(r"(Duration +)[0-9.]+ s"), r"\1<duration>"),
    (re.compile(r"(Quollara version +)\S+"), r"\1<version>"),
)


@dataclass(frozen=True)
class _Block:
    """A Python block of a page, with what it should print."""

    code: str
    line: int
    skip: str | None
    output: str | None
    excerpt: bool


def _fenced(lines: list[str], start: int) -> tuple[str, int]:
    """Returns the body of the fence opened at ``start``, and the next line."""
    end = start + 1
    while lines[end].rstrip() != "```":
        end += 1
    return "\n".join(lines[start + 1 : end]) + "\n", end + 1


def _blocks(text: str) -> Iterator[_Block]:
    """Yields a page's Python blocks, in order."""
    lines = text.splitlines()
    skip: str | None = None
    index = 0
    while index < len(lines):
        line = lines[index]
        opened = _FENCE.match(line)
        if opened is None:
            marked = _SKIP.match(line)
            if marked:
                skip = marked.group(1)
            elif line.strip():
                skip = None
            index += 1
            continue
        start = index + 1  # the opening fence, counting from 1
        body, index = _fenced(lines, index)
        if opened.group(1) != "python":
            skip = None
            continue
        output: str | None = None
        excerpt = False
        # The output follows, after blank lines and an optional excerpt mark.
        ahead = index
        while ahead < len(lines) and not lines[ahead].strip():
            ahead += 1
        if ahead < len(lines) and lines[ahead] == _EXCERPT:
            excerpt = True
            ahead += 1
            while ahead < len(lines) and not lines[ahead].strip():
                ahead += 1
        if ahead < len(lines) and lines[ahead] == "```text":
            output, index = _fenced(lines, ahead)
        else:
            excerpt = False
        yield _Block(body, start, skip, output, excerpt)
        skip = None


def _normalized(text: str) -> list[str]:
    """Returns the lines of an output, without what varies between runs."""
    for pattern, replacement in _VARIES:
        text = pattern.sub(replacement, text)
    lines = text.strip("\n").splitlines()
    return [line.rstrip() for line in lines if not _SOMETIMES.match(line)]


def _prose(text: str) -> str:
    """Returns a page without its code blocks."""
    return re.sub(r"^```.*?^```$", "", text, flags=re.MULTILINE | re.DOTALL)


def _anchor(heading: str) -> str:
    """Returns the anchor GitHub gives a heading."""
    plain = re.sub(r"[^\w\- ]", "", heading.lower())
    return plain.replace(" ", "-")


def _in_order(wanted: list[str], printed: list[str]) -> bool:
    """Whether every wanted line appears in the printed lines, in order."""
    remaining = iter(printed)
    return all(any(line == seen for seen in remaining) for line in wanted)


def _page(page: Path) -> object:
    """Returns a page as a test parameter, marked live if it reads the network."""
    live = _LIVE in page.read_text(encoding="utf-8").splitlines()
    return pytest.param(
        page,
        id=str(page.relative_to(_ROOT)),
        marks=[pytest.mark.live] if live else [],
    )


@pytest.mark.parametrize("page", [_page(page) for page in _PAGES])
class TestDocumentationCode:
    def test_runs_and_prints_what_the_page_shows(
        self, page: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("FORCE_COLOR", raising=False)
        namespace: dict[str, object] = {"__name__": "__docs__"}
        for block in _blocks(page.read_text(encoding="utf-8")):
            if block.skip is not None:
                continue
            where = f"{page.relative_to(_ROOT)}:{block.line}"
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                exec(compile(block.code, where, "exec"), namespace)
            if block.output is None:
                continue
            wanted = _normalized(block.output)
            actual = _normalized(printed.getvalue())
            if block.excerpt:
                assert _in_order(wanted, actual), (where, actual)
            else:
                assert actual == wanted, where


@pytest.mark.parametrize(
    "page", _PAGES, ids=[str(page.relative_to(_ROOT)) for page in _PAGES]
)
class TestDocumentation:
    def test_every_output_follows_the_code_that_prints_it(self, page: Path) -> None:
        # Output is compared only right after its block: with prose between,
        # it would go unchecked. After a block that does not run, it is an
        # illustration.
        lines = page.read_text(encoding="utf-8").splitlines()
        ran_last = False
        prose = False
        index = 0
        while index < len(lines):
            line = lines[index]
            opened = _FENCE.match(line)
            if opened is None:
                if line.strip() and not line.startswith("<!--"):
                    prose = True
                index += 1
                continue
            skipped = index > 0 and bool(_SKIP.match(lines[index - 1]))
            if opened.group(1) == "text" and ran_last and prose:
                pytest.fail(f"{page.name}:{index + 1}: output after prose")
            ran_last = opened.group(1) == "python" and not skipped
            prose = False
            _, index = _fenced(lines, index)

    def test_links_lead_to_pages_and_headings(self, page: Path) -> None:
        text = page.read_text(encoding="utf-8")
        for target in _LINK.findall(_prose(text)):
            if target.startswith(("http://", "https://")):
                continue
            path, _, anchor = target.partition("#")
            linked = (page.parent / path).resolve() if path else page
            assert linked.is_file(), (page.name, target)
            if anchor and linked.suffix == ".md":
                headings = _HEADING.findall(_prose(linked.read_text(encoding="utf-8")))
                assert anchor in {_anchor(h) for h in headings}, (page.name, target)


class TestAnchor:
    @pytest.mark.parametrize(
        ("heading", "anchor"),
        [
            ("Compare runs under the same rule", "compare-runs-under-the-same-rule"),
            ("Every item, or any item", "every-item-or-any-item"),
            ("`where=` and names", "where-and-names"),
        ],
    )
    def test_follows_github(self, heading: str, anchor: str) -> None:
        assert _anchor(heading) == anchor


class TestBlocks:
    def test_output_belongs_to_the_block_before_it(self) -> None:
        page = "```python\nprint(1)\n```\n\n```text\n1\n```\n"

        (block,) = _blocks(page)

        assert block.output == "1\n"
        assert not block.excerpt

    def test_skip_mark_applies_to_the_next_block_only(self) -> None:
        page = (
            "<!-- skip: needs a server -->\n"
            "```python\nconnect()\n```\n"
            "Then:\n"
            "```python\nprint(2)\n```\n"
        )

        first, second = _blocks(page)

        assert first.skip == "needs a server"
        assert second.skip is None

    def test_excerpt_mark_makes_output_a_part(self) -> None:
        page = "```python\nprint(1)\n```\n<!-- excerpt -->\n```text\n1\n```\n"

        (block,) = _blocks(page)

        assert block.excerpt

    def test_text_block_after_prose_is_not_output(self) -> None:
        page = "```python\nx = 1\n```\n\nA tree:\n\n```text\nsrc/\n```\n"

        (block,) = _blocks(page)

        assert block.output is None


class TestNormalized:
    def test_masks_what_varies_between_runs(self) -> None:
        printed = (
            "  Run ID            eb1c04b1-4027-447a-8101-1ae8aa752436\n"
            "  Started at        2026-10-20T01:44:32+00:00\n"
            "  Duration          0.01 s\n"
            "  Quollara version  0.1.0\n"
        )

        assert _normalized(printed) == [
            "  Run ID            <run id>",
            "  Started at        <time>",
            "  Duration          <duration>",
            "  Quollara version  <version>",
        ]

    def test_leaves_out_the_read_completed_line(self) -> None:
        printed = (
            "  Data as of        2026-11-24T15:31:44+00:00\n"
            "  Read completed    2026-11-24T15:31:45+00:00\n"
            "  Modified at       2024-03-21T15:35:45+00:00\n"
        )

        assert _normalized(printed) == [
            "  Data as of        <time>",
            "  Modified at       <time>",
        ]

    def test_keeps_counts_and_words(self) -> None:
        assert _normalized("FAILED   between:quantity   75%   1\n") == [
            "FAILED   between:quantity   75%   1"
        ]


class TestInOrder:
    @pytest.mark.parametrize(
        ("wanted", "matches"),
        [(["a", "c"], True), (["c", "a"], False), (["a", "x"], False), ([], True)],
    )
    def test_requires_every_line_in_order(
        self, wanted: list[str], matches: bool
    ) -> None:
        assert _in_order(wanted, ["a", "b", "c"]) is matches
