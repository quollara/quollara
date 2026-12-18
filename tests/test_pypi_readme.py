"""Tests of .github/scripts/pypi_readme.py, which the release workflow runs."""

import functools
import importlib.util
import re
import textwrap
from pathlib import Path
from types import ModuleType

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_REPOSITORY = "https://github.com/quollara/quollara"
_PAGE = "https://github.com/quollara/quollara/blob/v0.1.0/"
_FILE = "https://raw.githubusercontent.com/quollara/quollara/v0.1.0/"
# Every address in Markdown or HTML: a link's, a picture's or a srcset's.
_ADDRESSES = re.compile(r'\]\(([^)\s]+)\)|(?:href|src|srcset)="([^"]*)"')


@functools.cache
def _script() -> ModuleType:
    """Returns the script, loaded from its path outside the package."""
    path = _ROOT / ".github" / "scripts" / "pypi_readme.py"
    spec = importlib.util.spec_from_file_location("pypi_readme", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rewrite(markdown: str) -> str:
    rewritten: str = _script().rewrite(markdown, _REPOSITORY, "v0.1.0")
    return rewritten


class TestRewrite:
    def test_link_opens_file_page_at_ref(self) -> None:
        assert _rewrite("[Concepts](docs/concepts.md)") == (
            f"[Concepts]({_PAGE}docs/concepts.md)"
        )

    def test_link_keeps_its_heading(self) -> None:
        assert _rewrite("[pip](docs/install.md#with-pip)") == (
            f"[pip]({_PAGE}docs/install.md#with-pip)"
        )

    def test_link_text_over_two_lines(self) -> None:
        assert _rewrite("the [user\nguide](docs/README.md)") == (
            f"the [user\nguide]({_PAGE}docs/README.md)"
        )

    def test_markdown_picture_loads_file(self) -> None:
        assert _rewrite("![Logo](docs/assets/logo.png)") == (
            f"![Logo]({_FILE}docs/assets/logo.png)"
        )

    def test_html_picture_loads_file(self) -> None:
        assert _rewrite('<img src="docs/assets/wordmark.png" alt="Quollara">') == (
            f'<img src="{_FILE}docs/assets/wordmark.png" alt="Quollara">'
        )

    def test_srcset_loads_each_file(self) -> None:
        markdown = '<source srcset="a/dark.svg, a/dark@2x.svg 2x">'
        assert _rewrite(markdown) == (
            f'<source srcset="{_FILE}a/dark.svg, {_FILE}a/dark@2x.svg 2x">'
        )

    def test_html_link_opens_file_page(self) -> None:
        assert _rewrite('<a href="LICENSE">license</a>') == (
            f'<a href="{_PAGE}LICENSE">license</a>'
        )

    def test_relative_forms_resolve_from_root(self) -> None:
        markdown = "[a](./docs/a.md) [b](/docs/b.md) [c](docs/x/../c.md)"
        assert _rewrite(markdown) == (
            f"[a]({_PAGE}docs/a.md) [b]({_PAGE}docs/b.md) [c]({_PAGE}docs/c.md)"
        )

    @pytest.mark.parametrize(
        "markdown",
        [
            "[site](https://quollara.github.io/quollara/)",
            "[mail](mailto:team@example.com)",
            "[below](#install)",
            '<img src="https://img.shields.io/badge/x-y-green">',
            "[cdn](//cdn.example.com/x.png)",
        ],
    )
    def test_absolute_address_unchanged(self, markdown: str) -> None:
        assert _rewrite(markdown) == markdown

    def test_fenced_code_unchanged(self) -> None:
        markdown = textwrap.dedent(
            """\
            [Concepts](docs/concepts.md)

            ```python
            rows = table[0](columns)
            html = '<img src="local.png">'
            ```
            """
        )
        assert _rewrite(markdown) == markdown.replace(
            "(docs/concepts.md)", f"({_PAGE}docs/concepts.md)"
        )

    def test_path_out_of_repository_raises(self) -> None:
        with pytest.raises(ValueError, match=r"\.\./other\.md leads out"):
            _rewrite("[other](../other.md)")

    def test_repository_not_on_github_raises(self) -> None:
        with pytest.raises(ValueError, match="is not a repository on GitHub"):
            _script().rewrite("[a](a.md)", "https://gitlab.com/q/q", "v0.1.0")

    def test_readme_keeps_no_relative_address(self) -> None:
        readme = (_ROOT / "README.md").read_text(encoding="utf-8")
        rewritten = _rewrite(readme)
        addresses = [
            address.strip().split(" ")[0]
            for found in _ADDRESSES.finditer(_prose(rewritten))
            for value in found.groups()
            if value
            for address in value.split(",")
        ]
        assert addresses
        relative = [
            address
            for address in addresses
            if not address.startswith(("https://", "#"))
        ]
        assert relative == []


class TestRepositoryUrl:
    def test_reads_repository_entry(self, tmp_path: Path) -> None:
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(
            '[project]\nname = "x"\n\n[project.urls]\n'
            'Documentation = "https://docs.example.com"\n'
            'Repository = "https://github.com/owner/name"\n',
            encoding="utf-8",
        )
        assert _script().repository_url(pyproject) == "https://github.com/owner/name"

    def test_missing_repository_entry_raises(self, tmp_path: Path) -> None:
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text('[project]\nname = "x"\n', encoding="utf-8")
        with pytest.raises(KeyError):
            _script().repository_url(pyproject)


class TestMain:
    def test_rewrites_readme_in_place(self, tmp_path: Path) -> None:
        pyproject = tmp_path / "pyproject.toml"
        pyproject.write_text(
            f'[project]\nname = "x"\n\n[project.urls]\nRepository = "{_REPOSITORY}"\n',
            encoding="utf-8",
        )
        readme = tmp_path / "README.md"
        readme.write_text("See [Concepts](docs/concepts.md).\n", encoding="utf-8")

        status = _script().main(
            ["--ref", "v0.1.0", "--pyproject", str(pyproject), str(readme)]
        )

        assert status == 0
        assert readme.read_text(encoding="utf-8") == (
            f"See [Concepts]({_PAGE}docs/concepts.md).\n"
        )


def _prose(text: str) -> str:
    """Returns a page without its code blocks."""
    return re.sub(r"^ *```.*?^ *```$", "", text, flags=re.MULTILINE | re.DOTALL)
