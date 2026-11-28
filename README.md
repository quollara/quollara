<p align="center" class="qa-hero">
  <img src="docs/assets/wordmark.png" alt="Quollara" width="560">
</p>

Quollara is a Python data-quality library that exactly implements your intent,
runs the same on any source, and gives you consistent records for understanding
quality over time.

You write down what must be true of a dataset, such as "every trip records how
many passengers it carried", "no fare is negative" or "this month's file
arrived with the agreed columns", and Quollara checks it, on a file, a folder,
a DataFrame or a table in your warehouse. Each run leaves a record of what it
checked, on which data, and what it found.

## Install

With pip:

```sh
pip install quollara
```

With uv:

```sh
uv add quollara
```

Quollara needs Python 3.12 or newer. The base install checks data in memory and
in files, and computes the checks with Polars in your Python process. SFTP and
each database or warehouse need an extra, listed in [checking data where it
lives](#checking-data-where-it-lives).

## Quick start

A suite holds a dataset and the checks it must pass. Each check applies a
built-in rule to a column. `qa.run` runs the suite with a runtime, here Polars
in your Python process, and `qa.report.show` prints the result.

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
data section says what was read and when, and each check shows its status, what
it asks in plain words, how many rows failed it, and why.

## Why use Quollara

A check is useful only if people can trust its result. Quollara makes each
check say what it asks, give the same answer on every engine, and leave
evidence that you can question later.

### You can read what each check asks

Each check describes itself in a plain sentence, such as "fare_amount is at
least 0. Rows missing fare_amount are skipped." Quollara builds the sentence
from the check's definition, so the sentence always matches what runs.
Engineers, data owners and AI agents review the same sentence.

### You can try a check before it meets real data

`qa.testing.evaluate` runs a check on a few rows that you write. It shows the
outcome of each row: passed, failed, or skipped because a value is missing. Put
it in a unit test to confirm that a check means what you intended, whether you
or an AI agent wrote it.

### The same check gives the same answer on every engine

Quollara defines what each rule computes, including missing values, rounding
and dates, and tests every supported engine against that definition. If an
engine cannot compute a check as defined, the check reports an error, not a
different answer. When you move a table to another engine, run the same suite
on both sides to compare them.

### It checks the delivery, not only the rows

A missing file has no rows to fail a check. A suite can require each delivery
to be present and readable, to have the agreed columns and enough rows, or to
be written after a given time. The run checks the delivery first, and reports a
missing month or a changed schema with its reason.

### Every run leaves a record you can question

Each run gives a record of what was read and when, each check's words, version,
counts and outcome, and why anything was left undecided. Records become tables
with the same columns every time. Query them to find which deliveries failed,
when a check was relaxed, or whether a pass came from repaired data. The
dashboards and alerts that you build on them are yours to shape.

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

The [tutorial](docs/tutorial.md) checks a month of New York taxi trips, read
straight from the city's website, and walks through the report and the failing
rows. [Concepts](docs/concepts.md) names the parts of Quollara and the promises
it keeps during a run. From there, the [user guide](docs/README.md) takes each
part in the order a run uses it: [sources](docs/sources/README.md), [delivery
checks](docs/delivery.md), [check options](docs/checks.md) and [testing
checks](docs/testing.md), [runtimes](docs/runtimes.md),
[results](docs/results.md), [reports](docs/reports.md) and [run
records](docs/records.md). The [built-in rules](docs/rules/README.md) are in
the reference.

## Development

[Contributing](CONTRIBUTING.md) sets up a development environment, runs the
checks and links to the guidelines for pull requests.

## License

Quollara is licensed under the [Apache License 2.0](LICENSE).
