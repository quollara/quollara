<p align="center" class="qa-hero">
  <img src="docs/assets/wordmark.png" alt="Quollara" width="560">
</p>

Bad data rarely announces itself. Quollara checks the data your reports and
decisions depend on, tells you in plain words when something is wrong, and
helps you understand how its quality changes over time.

Quollara is a Python library. You write down what must be true of a
dataset, such as "every trip records how many passengers it carried", "no
fare is negative" or "this month's file arrived with the agreed columns",
and Quollara checks it, on a file, a folder, a DataFrame or a table in your
warehouse. Each run leaves a record of what it checked, on which data, and
what it found.

## Install

With pip:

```sh
pip install quollara
```

With uv:

```sh
uv add quollara
```

Quollara needs Python 3.12 or newer. The base install checks data in memory,
files on disk, at an http(s) URL or in S3 or Cloud Storage, and CKAN
open-data portals, and computes the checks in your Python process with
Polars. Files on an SFTP server need `quollara[sftp]`, and tables in a
warehouse the extra named after it, as
[checking data where it lives](#checking-data-where-it-lives) explains.

## Quick start

This example checks four orders held in memory, few enough to see every
problem by eye: one order has no ID, one quantity is 250, and one status is
"lost". Each of the three checks is made from a built-in rule, and the suite
groups them with the data they check. `qa.run` computes them, here with
Polars in your Python process, and `qa.report.show` prints what it found.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3, None],
        "quantity": [5, 2, 250, 1],
        "status": ["new", "paid", "lost", "paid"],
    },
    name="orders",
)
suite = qa.Suite(
    "orders",
    dataset=orders,
    checks=[
        qa.rules.NotNull("order_id"),
        qa.rules.Between("quantity", 1, 100),
        qa.rules.InSet("status", ["new", "paid", "shipped"]),
    ],
)

result = qa.run(suite, runtime=PolarsRuntime())
qa.report.show(result)
```

```text
orders: FAILED

Summary
  Checks            0 passed, 0 warned, 3 failed, 0 errors (3 checks)
  Rows read         4
  Suite version     7fa4eeb992a8

Data
  Dataset           orders
  Source            in-memory dict
  Source kind       in memory
  Data as of        2026-11-03T04:12:44+00:00
  Fingerprint       unavailable
  Consistency       shared memory
  Missing           no value, or not a number

Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   not_null:order_id                                                  75%       100%         1
         order_id has no missing values
         1 of 4 rows is missing order_id
FAILED   between:quantity                                                   75%       100%         1
         quantity is between 1 and 100. Rows missing quantity are
         skipped.
         1 of 4 values is outside [1, 100]; values range from 1 to
         250
FAILED   in_set:status                                                      75%       100%         1
         status is one of 'new', 'paid', 'shipped'. Rows missing
         status are skipped.
         1 of 4 values is not in the set

Run
  Run ID            51d65795-8b68-4b67-bb25-f71dbb36318f
  Started at        2026-11-03T04:12:44+00:00
  Duration          0.01 s
  Runtime           polars
  Quollara version  0.1.0
```

The report reads from top to bottom. The summary says how the run went, the
data section says what was read and when, and each check shows its status,
what it asks in plain words, how many rows failed it, and why.

## Why use Quollara

A data-quality check is worth something only if people can trust what it
says. That trust breaks in familiar places: a check that does not ask what
its author meant, a check that answers one way on a laptop and another in the
warehouse, a month whose file never came while every check passed because
there was nothing to check, and a pile of past results that nobody can
question. Quollara is built for those places.

### You can read what each check asks

Every check describes itself in a plain sentence, such as "fare_amount is at
least 0. Rows missing fare_amount are skipped." The sentence is made from the
check's definition, so it always says what will run. Engineers, analysts,
the people who own the data, and AI agents that write checks for you all read
the same sentence, and can agree on what is being asked.

### You can try a check before it meets real data

`qa.testing.evaluate` runs a check on a few rows you write and shows what it
does with each one: whether the row passes, fails, or is skipped because a
value is missing. A developer can confirm a check's intent in a unit test,
and an AI agent can confirm a check it wrote before anyone runs it on
production data.

### The same check gives the same answer on every engine

Quollara defines what each rule computes, including what happens to missing
values, floating-point rounding and dates, and tests every engine it supports
against that definition: Polars in your Python process, and BigQuery,
Snowflake, SQL Server, PostgreSQL, MySQL, Trino and Spark inside their own
engines. When an engine cannot compute a check exactly as defined, the check
reports an error rather than a different answer. So when you move a table
from SQL Server to MySQL, or from your own servers to BigQuery, the same
suite run on both sides compares them like for like.

### It checks the delivery, not only the rows

Rows that never arrived fail no check. A suite can say what each delivery of
data must be: a file or partition that is there, can be read, has the agreed
columns and holds enough rows, or a file written after a given time. The run
decides that first, so a missing month or a changed schema is reported as
what it is, with the reason, instead of passing unnoticed.

### Every run leaves a record you can question

Each run's record says what was read, when, and what identifies it; each
check's words, version, counts and outcome; and why anything could not be
decided. Records become tables with the same columns every time, so months
later you can ask which deliveries failed, when a check was relaxed, or
whether a pass came from repaired data or from a looser check. Quollara gives
you those facts, and the dashboards, alerts and incident rules you build on
them stay yours to shape.

## Checking data where it lives

To check data where it lives, install the extra named after its engine. Each
extra brings that engine's source and runtime, so the checks run inside the
engine and the data stays there.

| Extra | Checks |
| --- | --- |
| `quollara[bigquery]` | BigQuery tables, inside BigQuery |
| `quollara[spark]` | Spark DataFrames, in your Spark session |
| `quollara[sqlserver]` | SQL Server tables, inside SQL Server |
| `quollara[trino]` | Trino tables and views, inside Trino |
| `quollara[postgres]` | PostgreSQL tables and views, inside PostgreSQL |
| `quollara[mysql]` | MySQL tables and views, inside MySQL |
| `quollara[snowflake]` | Snowflake tables, inside Snowflake |

You can combine extras, as in `quollara[bigquery,trino]`. Where a platform
already supplies Spark, install `quollara` alone, and the Spark source uses the
platform's PySpark. If you declare a source whose extra is missing, Quollara
raises `qa.MissingDependencyError` with the command that installs it.

## Where to go next

[Your first real run](docs/getting-started.md) checks a month of New York
taxi trips, read straight from the city's website, and walks through the
report and the failing rows. [How it fits together](docs/concepts.md) names
the parts of Quollara and the promises it keeps during a run. From there, the
[user guide](docs/README.md) takes each part in the order a run uses it:
[sources](docs/sources/README.md), the [built-in rules](docs/rules/README.md)
and [trying a check on a few rows](docs/testing.md),
[checking the delivery](docs/delivery.md),
[running on another engine](docs/engines.md), [results](docs/results.md), and
[reports and records](docs/records.md).

## Development

Quollara uses [uv](https://docs.astral.sh/uv/) for its environment, tests and
builds.

```sh
uv sync                              # create the environment
uv run pre-commit install            # install the git hooks
uv run pytest                        # the fast test suite
uv run pytest -m bigquery            # one integration's tests, by its name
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
It runs no live tests, so run them by hand before a release.

Coverage before a merge counts the live tests too, since the SQL engines'
dialects run only there:

```sh
uv run coverage run -m pytest && uv run coverage run -a -m pytest --live -m live
uv run coverage report
```

The documentation site is built from `docs/` with MkDocs and Material for
MkDocs, configured in `mkdocs.yml`; the README is its home page. To preview
it while you edit, and to build it as CI does:

```sh
uv run --only-group docs mkdocs serve           # http://127.0.0.1:8000, rebuilt on save
uv run --only-group docs mkdocs build --strict  # fails on a broken link or anchor
```

## License

Quollara is licensed under the [Apache License 2.0](LICENSE).
