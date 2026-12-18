"""Checks a release tag and prints the release's notes from the changelog.

The release workflow runs this script first, on the tag that started it. The
tag must name the version in ``pyproject.toml``, as ``v<version>``, and
``CHANGELOG.md`` must have that version's heading with the release's date,
such as ``## 0.1.0 — 2026-12-20``. The section under that heading becomes the
notes of the release on GitHub.

Run it from the repository's root::

    uv run --no-project python .github/scripts/release_notes.py v0.1.0
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path


class ReleaseError(Exception):
    """The tag, the version and the changelog do not agree."""


def notes(tag: str, version: str, changelog: str) -> str:
    """Returns the changelog's section for a release, after checking its tag.

    Args:
        tag: The tag that names the release, such as ``v0.1.0``.
        version: The version in ``pyproject.toml``, such as ``0.1.0``.
        changelog: The text of ``CHANGELOG.md``.

    Returns:
        The text between the version's heading and the next heading of the
        same level, without blank lines around it.

    Raises:
        ReleaseError: If the tag does not name the version, or the changelog
            has no heading for the version with a date.
    """
    if tag != f"v{version}":
        raise ReleaseError(f"the tag {tag} does not name version {version}")
    heading = re.compile(rf"^## {re.escape(version)} — (?P<rest>.*)$", re.MULTILINE)
    found = heading.search(changelog)
    if found is None:
        raise ReleaseError(f"CHANGELOG.md has no heading for {version}")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", found["rest"]):
        raise ReleaseError(
            f"CHANGELOG.md's heading for {version} says {found['rest']!r}, "
            "not the release's date as YYYY-MM-DD"
        )
    following = re.compile(r"^## ", re.MULTILINE).search(changelog, found.end())
    end = len(changelog) if following is None else following.start()
    return changelog[found.end() : end].strip("\n")


def main(argv: list[str] | None = None) -> int:
    """Prints a release's notes, or why its tag cannot be released.

    Args:
        argv: The command's arguments; the process's when None.

    Returns:
        The exit status: 0 with the notes printed, 1 with the problem printed.
    """
    parser = argparse.ArgumentParser(
        description="Checks a release tag and prints the release's notes."
    )
    parser.add_argument("tag", help="the release's tag, such as v0.1.0")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(),
        help="the repository's root (default: the current folder)",
    )
    arguments = parser.parse_args(argv)
    with (arguments.root / "pyproject.toml").open("rb") as stream:
        version = str(tomllib.load(stream)["project"]["version"])
    changelog = (arguments.root / "CHANGELOG.md").read_text(encoding="utf-8")
    try:
        print(notes(arguments.tag, version, changelog))
    except ReleaseError as error:
        print(f"Cannot release: {error}.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
