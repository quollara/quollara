"""Rewrites the README's repository paths for its copy on PyPI.

GitHub and the docs site show README.md with paths relative to the
repository, such as ``docs/concepts.md``. PyPI shows the README as the
project's description, with no repository to find those paths in. The release
workflow runs this script on its checkout before it builds the package, so
each path becomes an address at the released tag: a link opens the file's
page on GitHub, and a picture loads the file itself. The README in the
repository does not change.

Run it from the repository's root::

    uv run --locked python .github/scripts/pypi_readme.py --ref v0.1.0 README.md
"""

from __future__ import annotations

import argparse
import posixpath
import re
import sys
import tomllib
from pathlib import Path

# A Markdown link or picture, ``[text](target)`` or ``![text](target)``.
_MARKDOWN = re.compile(r"(?P<text>!?\[[^\]]*\])\((?P<target>[^)\s]+)\)")
# An HTML attribute that holds an address: a link's or a picture's.
_ATTRIBUTE = re.compile(r'(?P<name>href|src|srcset)="(?P<value>[^"]*)"')
# A fenced code block, whose text is code and not links.
_FENCE = re.compile(r"^ *```.*?^ *```$", re.MULTILINE | re.DOTALL)
# An address with a scheme, such as https: or mailto:.
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)


def rewrite(markdown: str, repository: str, ref: str) -> str:
    """Returns the README with each repository path made absolute at a ref.

    A link becomes the file's page on GitHub, ``<repository>/blob/<ref>/…``,
    and a picture the file itself, on ``raw.githubusercontent.com``. An
    address with a scheme, a heading on the same page, and the text of
    fenced code blocks stay as they are.

    Args:
        markdown: The README's text.
        repository: The repository's address on GitHub, such as
            ``https://github.com/quollara/quollara``.
        ref: The tag, branch or commit the addresses point at, such as
            ``v0.1.0``.

    Returns:
        The README's text with absolute addresses.

    Raises:
        ValueError: If the repository is not on GitHub, or a path leads out
            of the repository.
    """
    owner_and_name = repository.removeprefix("https://github.com/").strip("/")
    if owner_and_name == repository or owner_and_name.count("/") != 1:
        raise ValueError(f"{repository} is not a repository on GitHub")
    page = f"https://github.com/{owner_and_name}/blob/{ref}/"
    file = f"https://raw.githubusercontent.com/{owner_and_name}/{ref}/"

    def markdown_target(found: re.Match[str]) -> str:
        base = file if found["text"].startswith("!") else page
        return f"{found['text']}({_absolute(found['target'], base)})"

    def attribute(found: re.Match[str]) -> str:
        name, value = found["name"], found["value"]
        if name == "href":
            value = _absolute(value, page)
        elif name == "src":
            value = _absolute(value, file)
        else:
            value = _sources(value, file)
        return f'{name}="{value}"'

    def prose(text: str) -> str:
        return _ATTRIBUTE.sub(attribute, _MARKDOWN.sub(markdown_target, text))

    parts: list[str] = []
    start = 0
    for block in _FENCE.finditer(markdown):
        parts.append(prose(markdown[start : block.start()]))
        parts.append(block.group(0))
        start = block.end()
    parts.append(prose(markdown[start:]))
    return "".join(parts)


def repository_url(pyproject: Path) -> str:
    """Returns the repository's address from ``[project.urls]``.

    Args:
        pyproject: The path of ``pyproject.toml``.

    Returns:
        The address its ``Repository`` entry gives.

    Raises:
        KeyError: If ``[project.urls]`` has no ``Repository`` entry.
    """
    with pyproject.open("rb") as stream:
        project = tomllib.load(stream)["project"]
    return str(project["urls"]["Repository"])


def _absolute(target: str, base: str) -> str:
    """Returns a repository path as an address under a base.

    Raises:
        ValueError: If the path leads out of the repository.
    """
    if not target or _SCHEME.match(target) or target.startswith(("#", "//")):
        return target
    path, hash_sign, anchor = target.partition("#")
    resolved = posixpath.normpath(path.lstrip("/"))
    if resolved == ".." or resolved.startswith("../"):
        raise ValueError(f"{target} leads out of the repository")
    if resolved == ".":
        resolved = ""
    return f"{base}{resolved}{hash_sign}{anchor}"


def _sources(srcset: str, base: str) -> str:
    """Returns a ``srcset`` with each picture's path as an address."""
    candidates = []
    for candidate in srcset.split(","):
        address, space, width = candidate.strip().partition(" ")
        candidates.append(f"{_absolute(address, base)}{space}{width}")
    return ", ".join(candidates)


def main(argv: list[str] | None = None) -> int:
    """Rewrites a README in place for PyPI.

    Args:
        argv: The command's arguments; the process's when None.

    Returns:
        The exit status, 0.
    """
    parser = argparse.ArgumentParser(
        description="Rewrites the README's repository paths for its copy on PyPI."
    )
    parser.add_argument("readme", type=Path, help="the README to rewrite")
    parser.add_argument(
        "--ref", required=True, help="the tag the addresses point at, such as v0.1.0"
    )
    parser.add_argument(
        "--pyproject",
        type=Path,
        default=Path("pyproject.toml"),
        help="where [project.urls] gives the repository (default: pyproject.toml)",
    )
    arguments = parser.parse_args(argv)
    repository = repository_url(arguments.pyproject)
    text = arguments.readme.read_text(encoding="utf-8")
    arguments.readme.write_text(
        rewrite(text, repository, arguments.ref), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
