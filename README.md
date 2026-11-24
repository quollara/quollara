# Quollara

Quollara is a Python SDK for defining data-quality checks you can trust over
time.

That trust follows each check from intent to record. A check describes itself
in plain words, and you can try it on a few rows, so you can confirm it means
what you intended before it meets real data. It then computes the same result
on every engine, or reports an error that says why. Each run records what was
checked, on which data, and under which version of each check. Data
engineers, analysts, data product owners and AI agents can all analyze those
records and interpret them the same way.

## Install

```sh
pip install quollara        # or: uv add quollara
```

Quollara needs Python 3.12 or newer. The base install checks data in memory,
files on disk, at an http(s) URL or in S3 or Cloud Storage, and CKAN
open-data portals, and computes the checks in your Python process with
Polars. Files on an SFTP server need `quollara[sftp]`.

To check data where it lives, add the extra named after its engine. Each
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

## Quick start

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

## How you work with Quollara

Say your team owns the `orders` table from the quick start. You promise the
teams who use it that every order has an ID, that quantities are between 1 and
100, and that each status is one the business knows. This section follows
those promises from the moment you write them to the record you keep.

### Write the promises as checks

Each promise becomes one check, built from a rule. The quick start used three
built-in rules, `NotNull`, `Between` and `InSet`. Quollara has
[fifteen built-in rules](docs/rules/README.md), each for one kind of promise
about rows, and `Satisfies` takes a condition of your own. You can write the
checks yourself, or ask an AI agent to write them from your requirements.

### Read what each check asks

Before you trust a check, read what it asks. Every check describes itself in
plain words, and reports show the same sentence beside its result. This is how
you confirm that a check, whoever wrote it, means what you intended.

```python
for check in suite.checks:
    print(f"{check.check_id}: {check.describe()}")
```

```text
not_null:order_id: order_id has no missing values
between:quantity: quantity is between 1 and 100. Rows missing quantity are skipped.
in_set:status: status is one of 'new', 'paid', 'shipped'. Rows missing status are skipped.
```

### Try a check on a few rows

You can try a check on rows you write yourself, before it meets real data.
`qa.testing.evaluate` shows what the check does with each row, including the
rows it skips because a value is missing.

```python
print(qa.testing.evaluate(
    qa.rules.Between("quantity", 1, 100),
    [{"quantity": 5}, {"quantity": 250}, {"quantity": None}],
))
```

```text
quantity is between 1 and 100. Rows missing quantity are skipped.

row  quantity  verdict
0    5         passes
1    250       fails
2    —         skipped: quantity is missing

The check fails on these rows: 1 of 2 values is outside [1, 100]; values range from 5 to 250
```

The last row surprises some readers: a missing quantity is skipped, not
failed. If a quantity is required, the `NotNull("quantity")` rule says so, and
you can try that check the same way. [Testing your checks](docs/testing.md)
explains the verdicts and how to use them in your own tests.

### Run the checks where the data lives

The quick start ran in your Python process. When the table lives in BigQuery,
the same checks run inside BigQuery, and only their results come back.

<!-- skip: needs Google Cloud credentials and the network -->
```python
from quollara.runtimes.bigquery import BigQueryRuntime

warehouse = qa.sources.BigQuery(project="your-project", location="US")
orders_table = warehouse.table("your-project.sales.orders")
in_bigquery = qa.Suite("orders", dataset=orders_table, checks=suite.checks)
in_warehouse = qa.run(in_bigquery, runtime=BigQueryRuntime())
```

Quollara defines what every check computes, and each engine is tested against
that definition, so a check gives the same result on BigQuery, Spark, SQL
Server, Trino and Polars. When an engine cannot compute a check exactly, the
check reports an error instead of a different answer.
[Sources](docs/sources/README.md) describes each source and what its run
records.

### Check that the delivery arrived

Checks on rows say nothing about rows that never arrived: a day with no rows
passes every one of them. When each day brings a new partition of `orders`,
give the suite a delivery. The run then first decides whether that day's
rows are there, can be read, have the expected columns and are not empty, and
fails, saying why, before any check runs. The scheduler that starts the run
says which day it is.

```python
from datetime import date

daily = qa.sources.InMemory(
    {"order_id": [1, 2], "quantity": [5, 2], "status": ["new", "paid"],
     "day": [date(2026, 11, 12)] * 2},
    name="orders",
)
for run_date in (date(2026, 11, 12), date(2026, 11, 13)):
    day_suite = qa.Suite(
        "orders_daily",
        dataset=daily,
        delivery=qa.Delivery(availability=qa.delivery.TablePartition(day=run_date)),
        checks=suite.checks,
    )
    delivered = qa.run(day_suite, runtime=PolarsRuntime())
    print(run_date, delivered.status, delivered.delivery.availability.message)
```

```text
2026-11-12 passed None
2026-11-13 failed no rows where day is 2026-11-13
```

The same works for a file dropped every morning, a folder per day in a data
lake, and a file overwritten in place, as
[checks on the delivery](docs/delivery.md) explains.

### Look at the failing rows

Results and reports never hold your rows. When you want to see the rows that
failed, ask the run for them.

```python
failures = qa.FailingRows(limit=100)
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.all().to_pylist():
    print(row)
```

```text
{'order_id': 3, 'quantity': 250, 'status': 'lost', 'failed_checks': ['between:quantity', 'in_set:status']}
{'order_id': None, 'quantity': 1, 'status': 'paid', 'failed_checks': ['not_null:order_id']}
```

Each row appears once, with the checks it failed. [Results](docs/results.md)
describes the counts, statuses and errors of a run, and the failing rows.

### Keep the record and follow quality over time

Every run gives one JSON document, its record, which you keep wherever your
application keeps history. Here the team fixes the data and runs the same
checks again the next day.

```python
import json

fixed = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3, 4],
        "quantity": [5, 2, 25, 1],
        "status": ["new", "paid", "shipped", "paid"],
    },
    name="orders",
)
next_day = qa.run(qa.Suite("orders", dataset=fixed, checks=suite.checks), runtime=PolarsRuntime())

saved = [json.loads(qa.report.to_json(run)) for run in (result, next_day)]
tables = qa.records.to_tables(saved)
checks = tables["check_results"].select(["check_id", "status", "failing"])
for row in checks.to_pylist():
    print(row)
```

```text
{'check_id': 'not_null:order_id', 'status': 'failed', 'failing': 1}
{'check_id': 'between:quantity', 'status': 'failed', 'failing': 1}
{'check_id': 'in_set:status', 'status': 'failed', 'failing': 1}
{'check_id': 'not_null:order_id', 'status': 'passed', 'failing': 0}
{'check_id': 'between:quantity', 'status': 'passed', 'failing': 0}
{'check_id': 'in_set:status', 'status': 'passed', 'failing': 0}
```

Saved records become tables with the same columns every time, ready for any
tool that reads Arrow or Parquet: one for the runs, one for the check results,
one for the delivery's steps, and others for what each run read and each
check's definition. Each check's row keeps its words and the
version of its definition. If someone relaxes a check, its version changes, so
a pass because the check was relaxed stays apart from a pass because the data
was repaired. [Reports and records](docs/records.md) shows how to save, reopen
and compare runs.

## How it works

```mermaid
flowchart LR
    suite["Suite<br/>a dataset and its checks"]
    rules["Rules<br/>say what to compute"]
    plan["One plan<br/>type-checked once"]
    runtime["Runtime<br/>Polars, or the engine<br/>that holds the table"]
    source["Source<br/>reads the data"]
    decide["Each rule decides<br/>from its computed values"]
    record["Run result<br/>the record of the run"]
    out["Reports and<br/>tables for analysis"]

    suite --> rules --> plan --> runtime
    source -- "read once per run" --> runtime
    runtime -- "computed values" --> decide --> record --> out
```

A rule never computes anything itself. It states what to compute in
Quollara's own expression language, and later decides pass or fail from the
values computed. A run gathers the expressions of every check into one plan
and checks their types once, so an error in a check reads the same whichever
engine runs it.

The runtime chooses how the data is read, and the source reads it. Data in
memory, files and CKAN tables are read once into a snapshot, which Polars
computes on in your process. Tables in BigQuery, PostgreSQL, MySQL, SQL
Server, Snowflake and Trino, and DataFrames in Spark, are checked inside their
engine, which holds one consistent read of them for the whole run.

Quollara defines in plain Python what each expression means. That definition
is what `qa.testing.evaluate` runs, and every runtime is tested against it on
the same data, including missing values, floating-point rounding and dates.

Finally the run records what it read, when, and which version of each check
ran, with each check's counts, words and outcome. Reports show that record,
and `qa.records.to_tables()` turns many records into tables for analysis.

## Learn more

The [user guide](docs/README.md) covers each part in depth. Start with
[the built-in rules](docs/rules/README.md) and
[what every check shares](docs/checks.md). Read
[checks on some of the rows](docs/some-rows.md) to check one day of a growing
table, and [conditions](docs/conditions.md) to write checks of your own with
`Satisfies`. [Sources](docs/sources/README.md) explains where data can come
from, [results](docs/results.md) and [reports and records](docs/records.md)
explain what a run gives back, and [pipelines](docs/pipelines.md) explains how
to run checks in a scheduled task. [Custom rules](docs/custom-rules.md) and
[testing your checks](docs/testing.md) complete the guide.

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

Coverage before a merge counts the live tests too, since the SQL engines'
dialects run only there:

```sh
uv run coverage run -m pytest && uv run coverage run -a -m pytest --live -m live
uv run coverage report
```

## License

Quollara is licensed under the [Apache License 2.0](LICENSE).
