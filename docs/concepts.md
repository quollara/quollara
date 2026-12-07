# Concepts

Quollara checks data against requirements you declare. It gives you a result
that says what it found, and a record you keep as evidence. This page explains
the parts you declare, how they fit together, and what a run gives back. Each
section links to the part of the user guide that explains the part in full.

<picture>
<source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/parts-dark.svg">
<img src="assets/diagrams/parts-light.svg" alt="The parts of a Quollara run">
</picture>

## How the parts fit together

A **source** says where the data lives, such as a file, a folder of
deliveries or a table in a warehouse. A **rule** is a type of requirement,
such as "a value is present" or "a value is between two limits". A **check**
applies a rule to your columns, with options such as its severity and the
share of rows that must pass. A **condition** is a statement about a row. A
check uses a condition to select its rows, or to state a requirement that no
built-in rule states. A **delivery** is the contract for the data that must
arrive: the file or partition, its columns and its minimum row count. A
**suite** puts these together for one dataset.

To check the data, you give the suite to `qa.run` with a **runtime**. The
runtime reads the data and computes the checks, in your Python process or
inside the engine that holds the data. The run gives back a **result**. You
show the result as a **report**, keep it as a **record**, and load its
**failing rows** to see which rows broke a check.

## A first run

This suite checks two requirements on three orders. The data is in memory,
so the example runs anywhere.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {"order_id": [101, 102, 103], "quantity": [2, 250, 1]},
    name="orders",
)
quantity = qa.rules.Between("quantity", 1, 100)
suite = qa.Suite(
    "orders",
    dataset=orders,
    checks=[qa.rules.NotNull("order_id"), quantity],
)
failures = qa.FailingRows()
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)

print(f"Run status:  {result.status.value}")
for check in result.checks:
    print(check.check_id)
    print(f"  Status:   {check.status.value}")
    print(f"  Message:  {check.message}")
```

```text
Run status:  failed
not_null:order_id
  Status:   passed
  Message:  0 of 3 rows are missing order_id
between:quantity
  Status:   failed
  Message:  1 of 3 values is outside [1, 100]; values range from 1 to 250
```

The run status is the worst status of its delivery steps and checks. Each
check has its own ID,
status and message, so a failed check never hides the result of another.

## Sources

A source identifies the data to check and how to reach it. `qa.sources`
reads data in memory, a file or a folder of files, a resource on a CKAN
portal, and tables in BigQuery, Snowflake, Spark, SQL Server, Trino,
PostgreSQL and MySQL. A file or folder can be local, on a web server, in S3,
in Google Cloud Storage or on an SFTP server, in CSV or Parquet.

Declaring a source reads nothing. The run reads the data once, and the result
keeps what it read: each file's location, size, modification time and
SHA-256, or the table and, where the engine gives one, its version. With
this evidence you can
tell which data a run checked, and whether two runs checked the same data.
See [Sources](sources/README.md).

## Deliveries

A delivery is the data a producer sends for one occasion, such as January's
file or one day's partition. `qa.Delivery` declares its contract: how to find
it, the columns it must have and the fewest rows it must hold. Before any
check runs, the run decides each delivery step in order: availability (is it
there?), readable (can it be read?), the expected schema (are the agreed
columns there, with their types?) and rows (does it hold enough rows?). If a
step fails, no check runs, and the failed step gives a reason code such as
`file_missing`.

Each delivery has a key made from its named values, such as
`month=2024-01-01`. Every run of the same delivery shares the key, so a rerun
after a fix is recorded under the delivery it fixes. The records then show
whether producers keep their contract, and whether deliveries arrive on time.
See [Deliveries](deliveries/README.md).

## Rules and checks

A rule is a type of requirement. `qa.rules` holds fifteen built-in rules,
such as `NotNull`, `Unique`, `Between` and `InSet`. One of them, `Satisfies`,
takes a condition of your own. A check is a rule applied to your columns, such as
`qa.rules.Between("quantity", 1, 100)`. Its options set the share of rows
that must pass (`mostly`), what a violation means for the run (`severity`),
the rows it applies to (`where`), and its name and description.

A built-in check judges each row it applies to: the row passes, fails, or is
skipped because a value the rule needs is missing. A row is invalid for a
check when a value it needs cannot be read as its type, or an expression on
the row fails. Each check has an ID, such as
`between:quantity`, and a version, a hash of its definition. A changed
requirement gets a new version, so you can tell results from before and
after the change apart. See [Rules](rules/README.md) and
[Check options](checks.md).

## Conditions

A condition is a statement about a row, written with `quollara.core.ir`,
such as `ir.col("status").ne("cancelled")`. A condition is true, false or
missing for each row.

Conditions have two uses. A `where=` condition selects the rows a check or a
suite applies to, such as the orders that are not cancelled. `Satisfies`
takes a condition as the requirement itself, such as a delivery date on or
after the order date. Every runtime computes a condition with the same
meaning. See [Write conditions](conditions/write.md) and
[Select rows](conditions/select-rows.md).

## Suites

A suite is the declaration for one dataset. It has a name, the dataset to
check, given as a source, and its checks. Optionally, it has a delivery, a
`where=` condition for the rows to check, and what counts as a missing
value. Quollara validates the
suite when you create it, so a mistake such as two checks with the same ID
fails before any data is read.

The suite's name identifies its results in reports and records. The suite
has a version made from its checks' IDs and versions, so you can find the
runs made under the same set of requirements. See [Suites](suites/README.md)
and [Run a suite](suites/run.md).

## Runtimes

A runtime reads the data and computes the checks. `PolarsRuntime` computes
them in your Python process, for data in memory, files, folders and CKAN.
The engine runtimes, such as `BigQueryRuntime` or `TrinoRuntime`, compute
them inside the engine that holds the table, so the rows stay where they
are. Every runtime gives each check the same meaning, so a check gives the
same answer on a file and on a table.

The runtime holds one read for the whole run, so every check sees the same
rows. The result records how it held the read, such as a pinned table
version or a copy. See [How a run holds its
read](runtimes/held-read.md).

## Runs and results

`qa.run` runs a suite and returns a `RunResult`. Once a run starts, it does
not raise an exception. A failure is part of the result, with the step where
the run stopped and the reason. Each check and the run itself have one of
five statuses, listed here from best to worst.

| Status | Meaning |
| --- | --- |
| `passed` | The requirement was met. A check with no rows to judge also passes. |
| `warned` | A check with warning severity was not met. A run whose worst status is `warned` passes. |
| `not_run` | A check was not decided, because the delivery failed or the run stopped first. |
| `failed` | A check with error severity, or a delivery step, was not met. |
| `error` | A check could not decide, or a step of the run failed. The other checks keep their results. |

`result.passed` is true when the run's status is `passed` or `warned`.
In a pipeline, `result.raise_for_failures()` raises `qa.ChecksFailedError`
when the run did not pass, so the task fails after you save the record. See
[Results](results.md).

## Records and reports

A result becomes a record with `result.to_dict()`: a JSON-compatible
document of everything the run found, with a schema version. Save each
record, and the records become the history of your data's quality. With
`qa.records`, you validate saved records and turn many of them into tables
to query.

A report shows a result to a person, in the terminal or a notebook with
`qa.report.show`, or as text, HTML or JSON. The failing rows are the rows
that broke a check, loaded from the same read when you ask for them with
`qa.FailingRows`.

```python
record = result.to_dict()
print(f"Schema version:  {record['schema_version']}")
print(f"Checks:          {len(record['checks'])}")
print("Failing rows of between:quantity:")
print(f"  {failures.for_check(quantity).to_pylist()}")
```

```text
Schema version:  1
Checks:          2
Failing rows of between:quantity:
  [{'order_id': 102, 'quantity': 250}]
```

See [Reports](reports.md), [Run records](records.md) and
[Record tables](record-tables.md).

## How a run works

`qa.run` takes the same steps for every suite. The delivery steps run only
when the suite declares a delivery, and the failing rows load only when you
ask for them.

<picture>
<source media="(prefers-color-scheme: dark)" srcset="assets/diagrams/run-dark.svg">
<img src="assets/diagrams/run-light.svg" alt="The steps of a Quollara run">
</picture>

1. The run finds the delivery, if the suite declares one. Run it when the
   delivery is due, and this step decides whether it arrived on time. If you
   declared a time, it also decides whether the delivery is up to date:
   `qa.delivery.FileChangedSince` fails a file written before that time. Where the source can look before it reads, such as a folder of
   files, a delivery that is not there is never read.
2. The run reads the data once. Every check uses this one read, so all the
   checks judge the same rows. With a delivery, this step also decides
   whether the delivery is readable: a damaged archive, a row with the wrong
   number of fields or text in the wrong encoding stops it here.
3. The run checks the delivery against its contract, if the suite declares
   one. It compares the columns, their types and their order with the
   expected schema, and the number of rows with the minimum.
4. The run computes every check on the read: your business requirements on
   the values. Each check's rule then decides the check's status from the
   computed values.
5. The run loads the failing rows, if you give `qa.run` a `qa.FailingRows`.
   The rows come from the same read as the counts.
6. The run cleans up what it created to hold the read, such as a copy of a
   table.

If the delivery breaks its contract in steps 1 to 3, no check runs. Each
check is `not_run` and names the delivery step that stopped it. The run then
cleans up and returns its result. A check that cannot decide is `error`, and
the other checks keep their results. Every outcome is in the result, so you
always learn where a run stopped and why, even when it could not read the
data.
