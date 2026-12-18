# Contributing to Quollara

Thank you for helping. This page sets up a development environment and runs
the checks. [Pull requests](contributing-docs/pull-requests.md) says how to
scope, title and describe a change, and how to disclose generative AI
tooling. [Releasing](contributing-docs/releasing.md) says how a release is
prepared, cut and published. [AGENTS.md](AGENTS.md) holds the code conventions: dependencies,
docstrings, tests, mocks, pre-commit hooks and versioning.

## Set up

Quollara uses [uv](https://docs.astral.sh/uv/) for its environment, tests and
builds.

```sh
uv sync                              # create the environment
uv run pre-commit install            # install the git hooks
```

## Run the checks

```sh
uv run pytest                        # the fast test suite
uv run pytest -m bigquery            # one integration's tests, by its name
uv run pytest --affected-since=main  # only the tests your changes can affect
uv run pytest --live -m live         # tests that need the network or a running service
uv run pre-commit run --all-files    # every check
```

Live tests run only with `--live`, so `-m bigquery` alone never starts a
billed job. The shared conformance suite runs on Polars and on a local Spark
session by default. Trino, SQL Server, PostgreSQL and MySQL join the live
tests when `QUOLLARA_TRINO_HOST`, `QUOLLARA_SQLSERVER_CONNECTION_STRING`,
`QUOLLARA_POSTGRES_CONNINFO` and `QUOLLARA_MYSQL_URL` are set. PostgreSQL
and MySQL also run the engine contract: each test table is loaded once and
all its cases are computed in one query, compared with the Polars runtime.
BigQuery and Snowflake bill each query, so they run the contract alone, when
`QUOLLARA_BIGQUERY_PROJECT` or the `QUOLLARA_SNOWFLAKE_*` settings are set.

Continuous integration runs every pre-commit hook, and the fast test suite on
Python 3.12, 3.13 and 3.14, for each push to `main` and each pull request.
A pull request leaves out the tests of integrations its changes cannot
affect: those whose code, the code they import, and the code that reaches
them, such as `Folder` for a store, are all unchanged. Changes to shared code
(`core`, `rules`, the Polars runtime and others), to dependencies or to the
test setup run every test. A push to `main` runs every test, and so does the
label `full tests needed` on a pull request. CI runs no live tests, so run
them by hand before a release, as [Releasing](contributing-docs/releasing.md)
says.

Coverage before a merge counts the live tests too, since the SQL engines'
dialects run only there:

```sh
uv run coverage run -m pytest && uv run coverage run -a -m pytest --live -m live
uv run coverage report
```

## Preview the documentation

The documentation site is built from `docs/` with MkDocs and Material for
MkDocs, configured in `mkdocs.yml`; the README is its home page. To preview
it while you edit, and to build it as CI does:

```sh
uv run --only-group docs mkdocs serve           # http://127.0.0.1:8000, rebuilt on save
uv run --only-group docs mkdocs build --strict  # fails on a broken link or anchor
```
