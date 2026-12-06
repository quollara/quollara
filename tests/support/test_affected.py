import subprocess
from pathlib import Path, PurePosixPath

import grimp
import pytest

from support.affected import Rule, Selection, changed_paths, select

INTEGRATIONS = ("spark", "ckan", "s3", "sql")


def graph() -> grimp.ImportGraph:
    """A small package: three integrations, the SQL compiler, and other code.

    Spark imports the SQL compiler, which imports the engine helpers. CKAN
    imports the fetching code, which imports the stores, so S3 is reached
    through it, as through the folder source. The package gathers its
    sources and the records, which no integration uses.
    """
    built = grimp.ImportGraph()
    for module in (
        "quollara",
        "quollara.core",
        "quollara.core.ir",
        "quollara.records",
        "quollara.report",
        "quollara.report._view",
        "quollara.rules",
        "quollara.rules.between",
        "quollara.runtimes",
        "quollara.runtimes.polars",
        "quollara.runtimes.spark",
        "quollara.runtimes._sql",
        "quollara.sources",
        "quollara.sources._engine",
        "quollara.sources._fetch",
        "quollara.sources.folder",
        "quollara.sources.memory",
        "quollara.sources.spark",
        "quollara.sources.ckan",
        "quollara.sources.ckan._portal",
        "quollara.sources.stores",
        "quollara.sources.stores.s3",
    ):
        built.add_module(module)
    for importer, imported in (
        ("quollara.runtimes.spark", "quollara.runtimes._sql"),
        ("quollara.runtimes._sql", "quollara.sources._engine"),
        ("quollara.sources.ckan._portal", "quollara.sources._fetch"),
        ("quollara.sources._fetch", "quollara.sources.stores"),
        ("quollara.sources.stores", "quollara.sources.stores.s3"),
        ("quollara.sources.folder", "quollara.sources._fetch"),
        ("quollara", "quollara.sources"),
        ("quollara", "quollara.records"),
        ("quollara.sources", "quollara.sources.spark"),
        ("quollara.sources", "quollara.sources.folder"),
    ):
        built.add_import(importer=importer, imported=imported)
    return built


@pytest.fixture
def rule() -> Rule:
    return Rule(INTEGRATIONS, graph())


class TestRule:
    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("src/quollara/runtimes/spark/__init__.py", {"spark"}),
            ("src/quollara/sources/spark/__init__.py", {"spark"}),
            ("src/quollara/sources/stores/s3.py", {"s3", "ckan"}),
            ("src/quollara/runtimes/_sql/__init__.py", {"spark", "sql"}),
        ],
        ids=["runtime", "source", "a store CKAN imports", "the SQL compiler"],
    )
    def test_an_integration_is_affected_by_its_own_code(
        self, rule: Rule, path: str, expected: set[str]
    ) -> None:
        assert rule.affected(path) == expected

    def test_an_integration_is_affected_by_what_it_imports_directly_or_not(
        self, rule: Rule
    ) -> None:
        assert rule.affected("src/quollara/sources/_engine.py") == {"spark", "sql"}

    def test_an_integration_is_affected_by_the_code_that_reaches_it(
        self, rule: Rule
    ) -> None:
        assert rule.affected("src/quollara/sources/folder.py") == {"s3"}
        assert rule.affected("src/quollara/sources/_fetch.py") == {"ckan", "s3"}

    def test_another_integration_does_not_reach_it(self, rule: Rule) -> None:
        assert rule.affected("src/quollara/sources/ckan/_portal.py") == {"ckan"}
        assert rule.affected("src/quollara/runtimes/spark/__init__.py") == {"spark"}

    def test_a_package_that_gathers_exports_reaches_no_integration(
        self, rule: Rule
    ) -> None:
        assert rule.affected("src/quollara/records.py") == set()

    def test_the_packages_holding_its_code_affect_it(self, rule: Rule) -> None:
        assert rule.affected("src/quollara/sources/__init__.py") == set(INTEGRATIONS)
        assert rule.affected("src/quollara/runtimes/__init__.py") == {"spark", "sql"}
        assert rule.affected("src/quollara/sources/stores/__init__.py") == {
            "ckan",
            "s3",
        }

    @pytest.mark.parametrize(
        "path",
        [
            "src/quollara/rules/between.py",
            "src/quollara/core/ir.py",
            "src/quollara/runtimes/polars/__init__.py",
            "src/quollara/sources/memory.py",
            "src/quollara/report/_view.py",
        ],
        ids=["rules", "core", "polars", "memory", "report"],
    )
    def test_code_every_integrations_tests_run_through_affects_every_integration(
        self, rule: Rule, path: str
    ) -> None:
        assert rule.affected(path) == set(INTEGRATIONS)

    @pytest.mark.parametrize(
        "path",
        [
            "pyproject.toml",
            "uv.lock",
            ".github/workflows/tests.yml",
            "tests/conftest.py",
            "tests/support/spark.py",
        ],
    )
    def test_the_environment_affects_every_integration(
        self, rule: Rule, path: str
    ) -> None:
        assert rule.affected(path) == set(INTEGRATIONS)

    @pytest.mark.parametrize(
        "path",
        [
            "src/quollara/records.py",
            "docs/delivery.md",
            "README.md",
            "tests/rules/test_between.py",
        ],
        ids=["code no integration uses", "docs", "readme", "a test"],
    )
    def test_other_paths_affect_no_integration(self, rule: Rule, path: str) -> None:
        assert rule.affected(path) == set()

    @pytest.mark.parametrize(
        "path",
        [
            "src/quollara/__init__.py",
            "src/quollara/py.typed",
            "src/quollara/new_module.py",
        ],
        ids=["the package", "a file of the package", "a module not in the graph"],
    )
    def test_a_path_it_cannot_place_affects_every_integration(
        self, rule: Rule, path: str
    ) -> None:
        assert rule.affected(path) == set(INTEGRATIONS)

    def test_a_file_that_is_not_a_module_belongs_to_its_package(
        self, rule: Rule
    ) -> None:
        assert rule.affected("src/quollara/sources/ckan/fields.json") == {"ckan"}

    def test_an_integration_without_code_is_refused(self) -> None:
        with pytest.raises(
            ValueError, match="no code in quollara for the integration 'oracle'"
        ):
            Rule(("spark", "oracle"), graph())


class TestSelection:
    SELECTION = Selection(
        {"ckan": "src/quollara/sources/_fetch.py"},
        frozenset(
            {
                PurePosixPath("tests/sources/spark/test_session.py"),
                PurePosixPath("tests/conformance"),
            }
        ),
    )

    @pytest.mark.parametrize(
        ("path", "markers"),
        [
            ("tests/core/test_ir.py", set()),
            ("tests/sources/ckan/test_portal.py", {"ckan"}),
            ("tests/sources/test_file.py", {"spark", "ckan"}),
            ("tests/sources/spark/test_session.py", {"spark"}),
            ("tests/conformance/test_rules.py", {"spark", "sql"}),
        ],
        ids=[
            "no marker",
            "an affected integration",
            "one of its integrations affected",
            "its file changed",
            "its folder's shared code changed",
        ],
    )
    def test_keeps_a_test_the_changes_can_affect(
        self, path: str, markers: set[str]
    ) -> None:
        assert self.SELECTION.keeps(PurePosixPath(path), markers)

    def test_leaves_out_a_test_of_integrations_no_change_affects(self) -> None:
        path = PurePosixPath("tests/runtimes/spark/test_runtime.py")

        assert not self.SELECTION.keeps(path, {"spark", "sql"})


class TestSelect:
    def test_names_the_first_path_that_affects_each_integration(
        self, rule: Rule
    ) -> None:
        selection = select(
            [
                "src/quollara/sources/_fetch.py",
                "src/quollara/runtimes/spark/__init__.py",
                "docs/sources/spark.md",
                "src/quollara/runtimes/_sql/__init__.py",
            ],
            rule,
        )

        assert selection.integrations == {
            "ckan": "src/quollara/sources/_fetch.py",
            "s3": "src/quollara/sources/_fetch.py",
            "spark": "src/quollara/runtimes/_sql/__init__.py",
            "sql": "src/quollara/runtimes/_sql/__init__.py",
        }

    def test_a_changed_test_module_runs_and_shared_test_code_runs_its_folder(
        self, rule: Rule
    ) -> None:
        selection = select(
            [
                "tests/sources/spark/test_session.py",
                "tests/conformance/strategies.py",
                "tests/runtimes/spark/conftest.py",
            ],
            rule,
        )

        assert selection.tests == {
            PurePosixPath("tests/sources/spark/test_session.py"),
            PurePosixPath("tests/conformance"),
            PurePosixPath("tests/runtimes/spark"),
        }
        assert selection.integrations == {}


def git(root: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *arguments],
        cwd=root,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """A repository with one commit on main, and a branch from it."""
    git(tmp_path, "init", "-q", "-b", "main")
    for name in ("kept.txt", "edited.txt", "moved.txt", "deleted.txt"):
        (tmp_path / name).write_text(name)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "start")
    git(tmp_path, "checkout", "-q", "-b", "feature")
    return tmp_path


class TestChangedPaths:
    def test_lists_committed_uncommitted_and_untracked_changes(
        self, repository: Path
    ) -> None:
        (repository / "edited.txt").write_text("edited")
        git(repository, "commit", "-q", "-am", "edit")
        git(repository, "mv", "moved.txt", "renamed.txt")
        (repository / "deleted.txt").unlink()
        (repository / "untracked.txt").write_text("new")

        assert changed_paths("main", repository) == [
            "deleted.txt",
            "edited.txt",
            "moved.txt",
            "renamed.txt",
            "untracked.txt",
        ]

    def test_counts_from_where_the_branch_left_the_commit(
        self, repository: Path
    ) -> None:
        git(repository, "checkout", "-q", "main")
        (repository / "kept.txt").write_text("changed on main")
        git(repository, "commit", "-q", "-am", "main moves on")
        git(repository, "checkout", "-q", "feature")
        (repository / "edited.txt").write_text("edited")
        git(repository, "commit", "-q", "-am", "edit")

        assert changed_paths("main", repository) == ["edited.txt"]

    def test_an_unknown_commit_cannot_be_compared(self, repository: Path) -> None:
        with pytest.raises(subprocess.CalledProcessError):
            changed_paths("no-such-commit", repository)
