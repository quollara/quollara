"""Runs the code in the README and the user guide, as a reader would.

Each page's Python blocks run in order, in one namespace, so a block can use
what an earlier one defined, and in an empty working folder. A block right
after ``<!-- skip: reason -->`` does not run; the reason says what it needs,
such as a cloud account. A ``text`` block right after a Python block is that
block's output and must match what it prints, apart from run IDs, times,
durations and the Quollara version, and the report's "Read completed" line,
which is shown only when the read ends in a later second than it started.
A block can be indented, as a step of a numbered list is; its output is
the next block at any indent. An output is always whole: no page cuts one, so
``<!-- excerpt -->`` is refused. A page that holds ``<!-- live -->`` reads
data over the network, and runs only with ``--live``. A page that holds
``<!-- service: NAME -->`` runs with that local service started, as
``support.pages`` defines it, and carries the service's marker.

A page can import the Python files in its own folder, as a reader who saved
them next to their code would. A block right after ``<!-- skip: the file
NAME -->`` shows one of those files, and must match it exactly. The working
folder shows in an output as ``/data``.
"""

import ast
import contextlib
import functools
import importlib
import importlib.util
import inspect
import io
import re
import shutil
import sys
import tempfile
import types
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import pytest
from support.pages import PLACEHOLDERS, SERVICES

import quollara as qa

_ROOT = Path(__file__).parents[1]
_PAGES = sorted([_ROOT / "README.md", *(_ROOT / "docs").rglob("*.md")])
_REFERENCE = _ROOT / "docs" / "reference"
# The plugin's guide to record tables in BigQuery, which lists them.
_BIGQUERY_GUIDE = (
    _ROOT
    / "plugins"
    / "quollara"
    / "skills"
    / "quollara-records-and-trackers"
    / "references"
    / "records-bigquery.md"
)
# A row of a Markdown table whose first cell is a name in backticks.
_NAMED_ROW = re.compile(r"^\| `(\w+)` \|")
_WEBSITE = _ROOT / "website"
# The modules whose public names, their __all__, the reference must list.
_PUBLIC_MODULES = (
    "quollara",
    "quollara.rules",
    "quollara.core.ir",
    "quollara.sources",
    "quollara.sources.stores",
    "quollara.delivery",
    "quollara.layouts",
    "quollara.formats",
    "quollara.report",
    "quollara.records",
    "quollara.testing",
    *(
        f"quollara.runtimes.{name}"
        for name in (
            "polars",
            "bigquery",
            "snowflake",
            "spark",
            "sqlserver",
            "trino",
            "postgres",
            "mysql",
        )
    ),
)

_FENCE = re.compile(r"^( *)```(\S*)\s*$")
_LINK = re.compile(r"\]\(([^)\s]+)\)")
_HEADING = re.compile(r"^#+ (.+)$", re.MULTILINE)
_SKIP = re.compile(r"^ *<!-- skip: (.+) -->$")
_SHOWN_FILE = re.compile(r"^the file (\S+)$")
# Where a page's working folder shows in its outputs.
_WORKING_FOLDER = "/data"
_EXCERPT = "<!-- excerpt -->"
_LIVE = "<!-- live -->"
_SERVICE = re.compile(r"^<!-- service: (\S+) -->$", re.MULTILINE)
# A report line that is there or not depending on how long the read took.
_SOMETIMES = re.compile(r"^\s*Read completed\s")
# A border of a reStructuredText table: runs of "=" separated by spaces.
_RST_TABLE_BORDER = re.compile(r"^\s*={2,}(?: +={2,})+\s*$")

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


def _fenced(lines: list[str], start: int) -> tuple[str, int]:
    """Returns the body of the fence opened at ``start``, and the next line.

    The body loses the fence's indent, so a block in a list item reads as
    it would at the margin.
    """
    indent = lines[start][: len(lines[start]) - len(lines[start].lstrip())]
    end = start + 1
    while lines[end].rstrip() != f"{indent}```":
        end += 1
    body = [line.removeprefix(indent) for line in lines[start + 1 : end]]
    return "\n".join(body) + "\n", end + 1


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
        if opened.group(2) != "python":
            skip = None
            continue
        output: str | None = None
        # The output follows, after blank lines.
        ahead = index
        while ahead < len(lines) and not lines[ahead].strip():
            ahead += 1
        if ahead < len(lines) and lines[ahead].strip() == "```text":
            output, index = _fenced(lines, ahead)
        yield _Block(body, start, skip, output)
        skip = None


def _hugged(code: str) -> list[int]:
    """Returns the lines where a split call or literal keeps its items together.

    The formatter keeps the items of a call that is too long for one line
    together on their own line when they fit there; a page puts each on its
    own line instead, as a trailing comma makes the formatter do.
    """
    hugged: list[int] = []
    for node in ast.walk(ast.parse(code)):
        match node:
            case ast.Call():
                items = [*map(_lines, node.args), *map(_lines, node.keywords)]
            case ast.List() | ast.Tuple() | ast.Set():
                items = [_lines(item) for item in node.elts]
            case ast.Dict():
                items = [
                    (_lines(key)[0] if key else _lines(value)[0], _lines(value)[1])
                    for key, value in zip(node.keys, node.values, strict=True)
                ]
            case _:
                continue
        if len(items) < 2 or node.lineno == node.end_lineno:
            continue
        rows = {line for item in items for line in item}
        if len(rows) == 1 and node.lineno not in rows:
            hugged.extend(rows)
    return sorted(hugged)


def _lines(node: ast.expr | ast.keyword) -> tuple[int, int]:
    """Returns the first and last line of a node."""
    end = node.end_lineno
    assert end is not None
    return node.lineno, end


@functools.cache
def _diagrams() -> ModuleType:
    """Returns website/diagrams.py, which draws the docs' diagrams."""
    spec = importlib.util.spec_from_file_location("diagrams", _WEBSITE / "diagrams.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Its dataclasses look their module up by name while they are made.
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        del sys.modules[spec.name]
    return module


def _normalized(text: str) -> list[str]:
    """Returns the lines of an output, without what varies between runs."""
    for pattern, replacement in _VARIES:
        text = pattern.sub(replacement, text)
    lines = text.strip("\n").splitlines()
    return [line.rstrip() for line in lines if not _SOMETIMES.match(line)]


def _prose(text: str) -> str:
    """Returns a page without its code blocks."""
    return re.sub(r"^ *```.*?^ *```$", "", text, flags=re.MULTILINE | re.DOTALL)


def _anchor(heading: str) -> str:
    """Returns the anchor GitHub gives a heading."""
    plain = re.sub(r"[^\w\- ]", "", heading.lower())
    return plain.replace(" ", "-")


def _public_docstrings(module: str) -> Iterator[tuple[str, str]]:
    """Yields the docstrings the reference renders for a module, by name.

    These are the module's own, each public name's, and those of the
    attributes a public class defines.
    """
    loaded = importlib.import_module(module)
    yield module, inspect.getdoc(loaded) or ""
    for name in loaded.__all__:
        value = getattr(loaded, name)
        if name.startswith("_") or isinstance(value, types.ModuleType):
            continue
        yield name, inspect.getdoc(value) or ""
        if inspect.isclass(value):
            for member, attribute in vars(value).items():
                if not member.startswith("_"):
                    yield f"{name}.{member}", inspect.getdoc(attribute) or ""


def _page(page: Path) -> object:
    """Returns a page as a test parameter, with the marks of what it needs.

    It is marked live if it reads the network, and with each service it runs
    against, so that a change to that integration runs it.
    """
    text = page.read_text(encoding="utf-8")
    marks = [getattr(pytest.mark, name) for name in _SERVICE.findall(text)]
    if _LIVE in text.splitlines():
        marks.append(pytest.mark.live)
    return pytest.param(page, id=str(page.relative_to(_ROOT)), marks=marks)


@pytest.mark.parametrize("page", [_page(page) for page in _PAGES])
class TestDocumentationCode:
    def test_runs_and_prints_what_the_page_shows(
        self, page: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A short folder, so that a path in a report wraps as the page shows.
        work = Path(tempfile.mkdtemp(prefix="docs-")).resolve()
        monkeypatch.chdir(work)
        monkeypatch.syspath_prepend(str(page.parent))
        monkeypatch.delenv("FORCE_COLOR", raising=False)
        text = page.read_text(encoding="utf-8")
        namespace: dict[str, object] = {"__name__": "__docs__"}
        # A test account's own names, which the page shows as placeholders.
        shown: dict[str, str] = {}
        with contextlib.ExitStack() as services:
            services.callback(shutil.rmtree, work, ignore_errors=True)
            for name in _SERVICE.findall(text):
                settings = services.enter_context(SERVICES[name]())
                for variable, value in settings.items():
                    monkeypatch.setenv(variable, value)
                    if variable in PLACEHOLDERS:
                        shown[value] = PLACEHOLDERS[variable]
            for block in _blocks(text):
                if block.skip is not None:
                    continue
                where = f"{page.relative_to(_ROOT)}:{block.line}"
                printed = io.StringIO()
                with contextlib.redirect_stdout(printed):
                    exec(compile(block.code, where, "exec"), namespace)
                if block.output is None:
                    continue
                wanted = _normalized(block.output)
                output = printed.getvalue()
                for value, placeholder in shown.items():
                    output = output.replace(value, placeholder)
                output = output.replace(str(work), _WORKING_FOLDER)
                assert _normalized(output) == wanted, where


@pytest.mark.parametrize(
    "page", _PAGES, ids=[str(page.relative_to(_ROOT)) for page in _PAGES]
)
class TestDocumentation:
    def test_never_cuts_an_output(self, page: Path) -> None:
        # A cut output would no longer be compared with what the code prints.
        assert _EXCERPT not in page.read_text(encoding="utf-8").splitlines()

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
                if line.strip() and not line.lstrip().startswith("<!--"):
                    prose = True
                index += 1
                continue
            skipped = index > 0 and bool(_SKIP.match(lines[index - 1]))
            if opened.group(2) == "text" and ran_last and prose:
                pytest.fail(f"{page.name}:{index + 1}: output after prose")
            ran_last = opened.group(2) == "python" and not skipped
            prose = False
            _, index = _fenced(lines, index)

    def test_splits_a_call_one_item_per_line(self, page: Path) -> None:
        for block in _blocks(page.read_text(encoding="utf-8")):
            lines = [block.line + row for row in _hugged(block.code)]
            assert not lines, f"{page.name}: put one item on each line at {lines}"

    def test_indents_a_block_in_a_list_by_four_spaces(self, page: Path) -> None:
        # The site's Markdown nests a block in a list item only at four
        # spaces; at fewer, the block would render after the list.
        lines = page.read_text(encoding="utf-8").splitlines()
        indents = [
            (number, len(opened.group(1)))
            for number, line in enumerate(lines, start=1)
            if (opened := _FENCE.match(line)) and len(opened.group(1)) % 4
        ]
        assert not indents, f"{page.name}: indent by four spaces at {indents}"

    def test_needs_only_services_that_exist(self, page: Path) -> None:
        needed = _SERVICE.findall(page.read_text(encoding="utf-8"))
        unknown = [name for name in needed if name not in SERVICES]
        assert not unknown, f"{page.name}: no such service {unknown}"

    def test_places_only_diagrams_that_exist(self, page: Path) -> None:
        # GitHub shows each picture's files; the site's hooks draw the
        # diagram in its place, so a picture they do not find stays a picture.
        text = page.read_text(encoding="utf-8")
        diagrams = _diagrams()
        placed = list(diagrams.PICTURE.finditer(text))
        assert text.count("assets/diagrams/") == 2 * len(placed), (
            f"{page.name}: a diagram's file outside a picture the site draws"
        )
        for picture in placed:
            name = picture["name"]
            assert name in diagrams.DIAGRAMS, f"{page.name}: no such diagram {name}"
            folder = (page.parent / picture["folder"]).resolve()
            assert folder == diagrams.FILES, f"{page.name}: {name} not in {folder}"

    def test_shows_files_as_they_are(self, page: Path) -> None:
        for block in _blocks(page.read_text(encoding="utf-8")):
            shown = _SHOWN_FILE.match(block.skip or "")
            if shown:
                file = page.parent / shown.group(1)
                assert block.code == file.read_text(encoding="utf-8"), (
                    f"{page.name}:{block.line}: not as {file.name} is"
                )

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


class TestHugged:
    def test_finds_items_kept_together_on_their_own_line(self) -> None:
        code = 'run(\n    "orders", dataset=orders, checks=checks\n)\n'
        assert _hugged(code) == [2]

    def test_accepts_one_item_per_line(self) -> None:
        code = 'run(\n    "orders",\n    dataset=orders,\n)\n'
        assert _hugged(code) == []

    def test_accepts_a_call_on_one_line(self) -> None:
        assert _hugged('run("orders", dataset=orders)\n') == []

    def test_accepts_a_single_item_on_its_own_line(self) -> None:
        assert _hugged('print(\n    f"{check.check_id} passed"\n)\n') == []

    def test_finds_hugged_dictionary_entries(self) -> None:
        assert _hugged('row = {\n    "card": 80, "gift": 20\n}\n') == [2]

    def test_accepts_a_single_dictionary_entry_on_its_own_line(self) -> None:
        assert _hugged('row = {\n    "card": [80, 90]\n}\n') == []


class TestReference:
    @pytest.mark.parametrize("module", _PUBLIC_MODULES)
    def test_lists_every_public_name(self, module: str) -> None:
        # A page lists a module's names with "::: module", or one name at a
        # time with "::: module.Name".
        shown = {
            line.removeprefix("::: ").strip()
            for page in _REFERENCE.glob("*.md")
            for line in page.read_text(encoding="utf-8").splitlines()
            if line.startswith("::: ")
        }
        loaded = importlib.import_module(module)
        public = [
            name
            for name in loaded.__all__
            if not name.startswith("_")
            and not isinstance(getattr(loaded, name), types.ModuleType)
        ]
        missing = [
            name
            for name in public
            if module not in shown and f"{module}.{name}" not in shown
        ]
        assert not missing, f"add to docs/reference: {module}: {missing}"

    @pytest.mark.parametrize("module", _PUBLIC_MODULES)
    def test_writes_docstring_tables_in_markdown(self, module: str) -> None:
        # The reference renders docstrings as Markdown, which shows the
        # borders of a reStructuredText table as text.
        written = [
            name
            for name, docstring in _public_docstrings(module)
            if any(_RST_TABLE_BORDER.match(line) for line in docstring.splitlines())
        ]
        assert not written, f"write these tables in Markdown: {module}: {written}"


class TestPluginGuides:
    def test_bigquery_guide_lists_the_record_tables(self) -> None:
        # The agent counts the record tables from this list, so it must
        # name every table of the records and nothing else.
        text = _BIGQUERY_GUIDE.read_text(encoding="utf-8")
        section = text.split("## Setup")[0]
        listed = {
            match.group(1)
            for line in section.splitlines()
            if (match := _NAMED_ROW.match(line))
        }
        assert listed == set(qa.records.to_tables([]))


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

    def test_reads_a_block_in_a_list_item_at_the_margin(self) -> None:
        page = (
            "1. Run it.\n\n"
            "   ```python\n   if True:\n       print(1)\n   ```\n\n"
            "   ```text\n   1\n   ```\n"
        )

        (block,) = _blocks(page)

        assert block.code == "if True:\n    print(1)\n"
        assert block.output == "1\n"

    def test_skip_mark_in_a_list_item_applies(self) -> None:
        page = (
            "1. Connect.\n\n"
            "   <!-- skip: needs a server -->\n"
            "   ```python\n   connect()\n   ```\n"
        )

        (block,) = _blocks(page)

        assert block.skip == "needs a server"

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
