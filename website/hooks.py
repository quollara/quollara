"""MkDocs hooks: the repository's README becomes the site's home page.

The repository has two entry pages, both written for GitHub: README.md, which
GitHub shows first, and docs/README.md, the guide's index. On the site the
README is the home page, ``index.md``, and the guide's index is ``guide.md``.
Links between pages are written as repository paths, so each page's links
are rewritten to where those pages are on the site. A link to a file outside
docs/, such as LICENSE, goes to the repository on GitHub when ``repo_url`` is
set, and is left as plain text otherwise.
"""

from __future__ import annotations

import posixpath
import re
import sys
from pathlib import Path
from typing import Any

from mkdocs.config.defaults import MkDocsConfig
from mkdocs.exceptions import PluginError
from mkdocs.structure.files import File, Files
from mkdocs.structure.pages import Page

ROOT = Path(__file__).resolve().parent.parent
# MkDocs loads this file by its path, so its folder is not importable.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from diagrams import PICTURE, render, stale  # noqa: E402

HOME = "index.md"
GUIDE = "guide.md"

# A Markdown link or image, ``[text](target)``, and an HTML ``src="target"``.
_LINK = re.compile(r"(!?\[[^\]]*\])\(([^)\s]+)\)")
_SRC = re.compile(r'(src=")([^"]+)(")')
# A picture with a light and a dark image, as GitHub shows it.
_THEMED = re.compile(
    r"<picture>\s*"
    r'<source media="\(prefers-color-scheme: dark\)" srcset="(?P<dark>[^"]+)">\s*'
    r'<img src="(?P<light>[^"]+)" alt="(?P<alt>[^"]*)">\s*'
    r"</picture>"
)


def on_config(config: MkDocsConfig) -> MkDocsConfig:
    """Stops the build while a diagram's files differ from what it draws.

    Raises:
        PluginError: If a diagram's file for GitHub is missing or out of date.
    """
    outdated = stale()
    if outdated:
        names = ", ".join(path.name for path in outdated)
        raise PluginError(
            f"The diagrams' files for GitHub are out of date ({names}). Write "
            "them again with: uv run --locked --only-group docs python "
            "website/diagrams.py"
        )
    return config


def on_files(files: Files, config: MkDocsConfig) -> Files:
    """Adds the README as the home page, and serves the guide's index as guide.md."""
    guide = files.get_file_from_path("README.md")
    if guide is not None:
        files.remove(guide)
        files.append(File.generated(config, GUIDE, abs_src_path=guide.abs_src_path))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    files.append(File.generated(config, HOME, content=readme))
    return files


def on_page_markdown(
    markdown: str, page: Page, config: MkDocsConfig, files: Files, **_: Any
) -> str:
    """Draws the page's diagrams, themes its pictures, and rewrites its links."""
    here = _repository_folder(page.file)
    on_site = posixpath.dirname(page.file.src_uri)
    repo_url = config.repo_url

    def link(found: re.Match[str]) -> str:
        text, target = found.groups()
        moved = _site_target(target, here, on_site, repo_url)
        if moved is None:
            return text[1:-1] if not text.startswith("!") else found.group(0)
        return f"{text}({moved})"

    def source(found: re.Match[str]) -> str:
        before, target, after = found.groups()
        moved = _site_target(target, here, on_site, repo_url)
        return f"{before}{moved or target}{after}"

    # GitHub shows a diagram's picture; the site draws it in the page.
    drawn = PICTURE.sub(lambda found: render(found["name"]), markdown)
    # GitHub picks a picture's image by the reader's system; the site shows
    # the image of its own theme.
    themed = _THEMED.sub(_by_theme, drawn)
    return _SRC.sub(source, _LINK.sub(link, themed))


def _by_theme(found: re.Match[str]) -> str:
    """The images of a light and dark picture, each shown in its own theme."""
    light, dark, alt = found["light"], found["dark"], found["alt"]
    return f"![{alt}]({light}#only-light)\n![{alt}]({dark}#only-dark)"


def _repository_folder(file: File) -> str:
    """The page's folder in the repository, such as ``docs/rules``.

    The README, made from the repository's root, is in ``.``.
    """
    if file.abs_src_path is None:
        return "."
    return posixpath.dirname(Path(file.abs_src_path).relative_to(ROOT).as_posix())


def _site_target(
    target: str, here: str, on_site: str, repo_url: str | None
) -> str | None:
    """Where a repository link leads on the site; None to keep only its text."""
    if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("#"):
        return target  # Another site, or a heading on the same page.
    path, _, anchor = target.partition("#")
    resolved = posixpath.normpath(posixpath.join(here, path))
    if resolved == "README.md":
        page = HOME
    elif resolved == "docs/README.md":
        page = GUIDE
    elif resolved.startswith("docs/"):
        page = resolved.removeprefix("docs/")
    elif repo_url:
        return f"{repo_url.rstrip('/')}/blob/main/{resolved}"
    else:
        return None
    relative = posixpath.relpath(page, on_site or ".")
    return f"{relative}#{anchor}" if anchor else relative
