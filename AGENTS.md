# Project Guideline for Agents

## Package management and builds

Use `uv` to manage dependencies and environments, run project commands, and build with `uv build`. Declare dependencies in `pyproject.toml`, separate runtime and development dependencies, and commit `uv.lock`; do not edit it manually. Keep dependency changes scoped to the task. Use `--locked` with `uv sync` and `uv run` in CI.

## Versioning

Follow [Semantic Versioning 2.0.0](https://semver.org/). The version lives only in `pyproject.toml`; `quollara.__version__` reads it from the installed package. The public API is what the user guide documents: the names `quollara` and its documented modules export, the meaning of each rule (the outcome a check gives on given data), the run-record schema, and the reason codes. A change that breaks any of these is major, a backward-compatible addition is minor, and a backward-compatible fix is a patch. A fix that changes a check's outcome is a patch only when the old outcome broke the rule's documented meaning; the changelog says so. A change to the run record's fields also bumps its `schema_version`.

Record each change users can see in `CHANGELOG.md` under the next version's `— unreleased` heading, in the same change. Bump the version once per release, not per change, at the level of the largest change under that heading, and never change a released version. Before 1.0.0, a breaking change bumps the minor version (0.1.0 → 0.2.0) and any other change bumps the patch version. [Releasing](contributing-docs/releasing.md) says how a release is prepared, cut and published.

The Claude Code plugin in `plugins/quollara` has its own version and changelog, released apart from the library: see [its guideline](plugins/AGENTS.md#versioning).

## Pull requests

Follow [the pull request guidelines](contributing-docs/pull-requests.md): one change per pull request, a Conventional Commits title (`type(scope): summary`, imperative, lowercase), the same form for commit subjects, every section of `.github/pull_request_template.md` filled in, and generative AI tooling disclosed in its `Generated-by:` line. Keep a branch local until it is complete and rebased onto `main`, and merge every pull request you open; never close one to open a replacement.

## Docstrings

Use [Google-style docstrings](https://google.github.io/styleguide/pyguide.html#38-comments-and-docstrings) to explain purpose, arguments, side effects, return value, and error raised.

## Unit testing

Use `pytest` to test observable behavior rather than implementation details. Keep tests focused, fast, deterministic, and independent. Cover meaningful success, boundary, and failure cases, and add regression tests for bug fixes. Use small fixtures, parametrization, and built-in helpers where appropriate. Validate each increment with relevant tests and run affected suites before completing work. Report checks run and any validation gaps.

Mirror the source tree: one test module per source module, and one `Test<Subject>` class per public class or function it tests. Name tests by the behavior they check, without repeating the subject. Share helpers that several modules use in `tests/support`. A test must be able to fail: never compute its expected value with the code under test, or assert only what it set up.

Each integration's tests carry its marker, a single word, so a change to one runs just them:

| Change in | Run |
| --- | --- |
| `sources/ckan` | `uv run --locked pytest -m ckan` |
| `runtimes/polars` | `uv run --locked pytest -m polars` |
| `sources/<engine>`, `runtimes/<engine>`, for `bigquery`, `spark`, `sqlserver`, `trino`, `postgres`, `mysql`, `snowflake` | `uv run --locked pytest -m <engine>` |
| `runtimes/_sql` | `uv run --locked pytest -m sql` |
| `sources/stores`, for `s3`, `gcs`, `sftp` | `uv run --locked pytest -m <store>` |
| anything else | `uv run --locked pytest` |

A pull request's CI runs `pytest --affected-since` with its base, which leaves out the tests of integrations the change cannot affect (`tests/support/affected.py`); a push to `main` runs every test. Run the same locally with `uv run --locked pytest --affected-since=main`.

Tests that need the network or a running service are marked `live` (every test in `tests/live` is), and run only with `--live`, whatever `-m` selects: `uv run --locked pytest -m bigquery --live` adds BigQuery's live tests.

Before merging, run the whole suite and the live tests with coverage (`uv run --locked coverage run -m pytest`, then `uv run --locked coverage run -a -m pytest --live -m live`, then `uv run --locked coverage report`), and the thorough generated-data profile (`uv run --locked pytest --hypothesis-profile=thorough`). The SQL engines' dialects are exercised only by their live tests, so coverage counts them. A new runtime or source connector registers its marker in `pyproject.toml` and its folder in `tests/conftest.py`, and a SQL engine joins `SQL_ENGINES` there. Its code lives in `sources/<marker>`, `runtimes/<marker>` or `sources/stores/<marker>`, so `--affected-since` can find it. A test that checks an integration together with code the integration does not import, such as a `File` compared with a CKAN resource, is not marked, so it always runs.

## Mocking

Keep the behavior under test real. Mock only boundaries that need isolation or control, such as external services or time; prefer real collaborators or lightweight implementations when practical. Name mock objects and fixtures `mock_<dependency>` and lightweight implementations descriptively, such as `InMemoryRepository`. Patch names where the code under test looks them up, and prefer autospecced mocks with realistic return values. Assert interactions only when they are part of the intended contract. Use separate integration tests to validate real adapters.

## Pre-commit hooks

Manage `pre-commit` and check tools as development dependencies in `pyproject.toml`, locked in `uv.lock`. Define `repo: local` hooks that invoke tools through `uv run --locked` in the project environment, without separate hook environments. The Claude Code plugin's validation is the one exception: its hook runs the `claude` command, as [its own guideline](plugins/AGENTS.md#checks) says.

Keep commit-time checks fast and scoped to relevant changed files using file/type filters and matching filename arguments. Install hooks with `uv run pre-commit install`. Validate changes with `uv run pre-commit run --files <paths>`; use `--all-files` in CI and when tooling or configuration changes require broader validation. Review automatic fixes and resolve failures rather than bypassing hooks. Keep slow or service-dependent tests separate.
