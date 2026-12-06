"""Which tests a change can affect, for ``pytest --affected-since``.

Each integration's tests carry its marker, such as ``spark`` or ``s3``. A
marked test is needed when a change touches the integration's own code,
code it imports, or code that builds every check; tests without a marker
always run. Whatever this module cannot place affects every integration, so
a mistake in it costs time, never a missed failure.
"""

from __future__ import annotations

import subprocess
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import grimp

PACKAGE = "quollara"

# A change to one of these can change the outcome of any test.
ENVIRONMENT = (
    "pyproject.toml",
    "uv.lock",
    ".github/workflows/",
    "tests/conftest.py",
    "tests/support/",
)

# Code every integration's tests run through, whether or not the integration
# imports it: it builds the checks and runs them, feeds them data in memory,
# runs them in Polars, and reports their results.
SHARED = (
    "quollara.api",
    "quollara.core",
    "quollara.delivery",
    "quollara.layouts",
    "quollara.report",
    "quollara.rules",
    "quollara.runtimes.polars",
    "quollara.sources.memory",
    "quollara.testing",
)

# Packages that gather what their modules export: importing one says nothing
# about using an integration, so the code that uses one is not found through
# them.
_GATHERING = ("quollara", "quollara.runtimes", "quollara.sources")

# Where an integration's own code is, by its marker's name.
_HOMES = (
    "quollara.runtimes.{}",
    "quollara.sources.{}",
    "quollara.sources.stores.{}",
    "quollara.runtimes._{}",
)


def _inside(module: str, package: str) -> bool:
    return module == package or module.startswith(f"{package}.")


def _users(
    graph: grimp.ImportGraph, modules: Collection[str], stop: Collection[str]
) -> set[str]:
    """Returns the modules that import any of these, directly or not.

    The search does not pass through a package that only gathers exports, or
    through another integration's code, whose tests carry its own marker.

    Args:
        graph: The package's import graph.
        modules: The integration's own modules.
        stop: The other integrations' own modules.
    """
    found: set[str] = set()
    waiting = list(modules)
    while waiting:
        for user in graph.find_modules_that_directly_import(waiting.pop()):
            if user in found or user in _GATHERING or user in stop:
                continue
            found.add(user)
            waiting.append(user)
    return found


def _parents(module: str) -> list[str]:
    """Returns the packages Python imports before the module itself."""
    parts = module.split(".")
    return [".".join(parts[:end]) for end in range(1, len(parts))]


class Rule:
    """Decides which integrations a changed path affects.

    An integration's tests run its own modules and every module they import,
    directly or not, with the packages that hold them. They also reach it the
    way users do, through the modules that import it, such as ``Folder`` for
    a store, and every module those import; but not through another
    integration, whose tests carry its own marker. And they run the code
    every integration's tests run through (``SHARED``).
    """

    def __init__(self, integrations: Collection[str], graph: grimp.ImportGraph):
        """Finds each integration's code and what it imports.

        Args:
            integrations: The integrations' marker names, such as ``spark``.
            graph: The package's import graph.

        Raises:
            ValueError: If an integration has no code in the package, so no
                change could be told to affect it.
        """
        self.integrations = frozenset(integrations)
        self._modules = frozenset(graph.modules)
        owns: dict[str, set[str]] = {}
        for name in self.integrations:
            homes = [home.format(name) for home in _HOMES]
            owns[name] = {m for m in graph.modules if any(_inside(m, h) for h in homes)}
            if not owns[name]:
                raise ValueError(f"no code in {PACKAGE} for the integration {name!r}")
        self._uses: dict[str, frozenset[str]] = {}
        for name, own in owns.items():
            others = {m for other, o in owns.items() if other != name for m in o}
            reached = own | _users(graph, own, stop=others)
            imported = {u for m in reached for u in graph.find_upstream_modules(m)}
            used = reached | imported
            self._uses[name] = frozenset(used | {p for m in used for p in _parents(m)})

    def affected(self, path: str) -> frozenset[str]:
        """Returns the integrations a change to a path affects.

        Args:
            path: The changed file, relative to the repository's root, with
                ``/`` between its parts.

        Returns:
            Every integration for the environment, a path the rule cannot
            place, or shared code; the integrations whose tests run a
            module; none for any other path, such as docs.
        """
        if path.startswith(ENVIRONMENT):
            return self.integrations
        if not path.startswith(f"src/{PACKAGE}/"):
            return frozenset()
        module = self._module(path)
        if module is None or module == PACKAGE:
            return self.integrations
        if any(_inside(module, package) for package in SHARED):
            return self.integrations
        return frozenset(n for n, used in self._uses.items() if module in used)

    def _module(self, path: str) -> str | None:
        """Returns the module a source path belongs to, or None.

        A file that is not a module, such as a JSON schema, belongs to the
        package that holds it.
        """
        parts = list(PurePosixPath(path).with_suffix("").parts[1:])
        if parts and parts[-1] == "__init__":
            parts.pop()
        while parts:
            module = ".".join(parts)
            if module in self._modules:
                return module
            parts.pop()
        return None


@dataclass(frozen=True)
class Selection:
    """The tests a change needs.

    Attributes:
        integrations: The integrations affected, with the first changed
            path that affects each.
        tests: Changed test modules, and folders whose shared test code
            changed, such as a ``conftest.py``: their tests always run.
    """

    integrations: Mapping[str, str] = field(default_factory=dict)
    tests: frozenset[PurePosixPath] = frozenset()

    def keeps(self, path: PurePosixPath, markers: Collection[str]) -> bool:
        """Says whether a test runs.

        Args:
            path: The test's file, relative to the repository's root.
            markers: The test's integration markers.

        Returns:
            True for a test without an integration marker, one in a changed
            test file or folder, or one of an affected integration.
        """
        if not markers or any(m in self.integrations for m in markers):
            return True
        return any(path == t or path.is_relative_to(t) for t in self.tests)


def select(paths: Iterable[str], rule: Rule) -> Selection:
    """Decides the tests a set of changed paths needs.

    Args:
        paths: The changed files, relative to the repository's root.
        rule: Which integrations each path affects.

    Returns:
        The integrations affected, and the changed test files and folders.
    """
    integrations: dict[str, str] = {}
    tests: set[PurePosixPath] = set()
    for path in sorted(paths):
        for name in sorted(rule.affected(path)):
            integrations.setdefault(name, path)
        changed = PurePosixPath(path)
        if changed.parts[:1] == ("tests",):
            is_module = changed.name.startswith("test_") and changed.suffix == ".py"
            tests.add(changed if is_module else changed.parent)
    return Selection(integrations, frozenset(tests))


def changed_paths(since: str, root: Path) -> list[str]:
    """Lists the files changed since a commit, uncommitted changes included.

    Args:
        since: A commit, such as ``origin/main``; changes are counted from
            where the current branch left it.
        root: The repository's root.

    Returns:
        Each changed, added, deleted or untracked file, relative to the root.

    Raises:
        OSError: If git cannot be run.
        subprocess.CalledProcessError: If git cannot compare, such as for
            an unknown commit.
    """

    def git(*arguments: str) -> list[str]:
        done = subprocess.run(
            ["git", *arguments],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.splitlines()

    # Without rename detection, a moved file lists both its old and new path.
    changed = git("diff", "--name-only", "--no-renames", "--merge-base", since)
    untracked = git("ls-files", "--others", "--exclude-standard")
    return sorted(set(changed) | set(untracked))
