# Quollara

Quollara is a Python SDK for checking data quality. Its built-in rules check
individual rows using one or more columns and identify the rows that fail.
You declare checks in Python, run them on data from anywhere, and get results
you can trust: every check either computes exactly what you declared, or
reports an `ERROR` that says why.

- **A library, not a service.** It runs in notebooks, scripts, pipelines,
  and scheduled jobs.
- **Every run checks a snapshot.** The data is read once, verified complete,
  and recorded: where it came from, when, and a byte fingerprint when available.
- **Nothing is guessed.** CSV columns are text unless you declare their
  types, and only empty fields are missing values.
- **Reports for people and machines:** the terminal, HTML, notebooks, and
  versioned JSON.
- **Failing rows go where you choose:** memory, a Parquet file, or a
  partitioned dataset in object storage. Reports hold no rows, though they
  can show a single value, such as a column's largest.

## Install

```sh
pip install quollara        # or: uv add quollara
```

Quollara needs Python 3.12 or newer. This installs everything needed to
check files (local, at a URL, or in object storage), CKAN portals, and data
in memory with Polars, in this process.

To check data where it lives, add the extra named after its engine. Each
extra brings that engine's source and runtime:

| Extra | Checks |
|---|---|
| `quollara[bigquery]` | BigQuery tables, inside BigQuery |
| `quollara[spark]` | Spark DataFrames, in your Spark session |
| `quollara[sqlserver]` | SQL Server tables, inside SQL Server |
| `quollara[trino]` | Trino tables and views, inside Trino |

Combine them as `quollara[bigquery,trino]`. Where a platform already
supplies Spark, install `quollara` alone, and the Spark source uses the
platform's PySpark. Declaring a source whose extra is missing raises
`qa.MissingDependencyError`, with the command that installs it.

## Quickstart

```python
import quollara as qa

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

result = qa.run(suite)
qa.report.show(result)
```

```text
orders: FAILED

Summary
  Checks            0 passed, 0 warned, 3 failed, 0 errors (3 checks)
  Rows read         4

Data
  Dataset           orders
  Source            in-memory dict
  Read at           2026-10-20T01:44:32+00:00

Checks
Status   Check                                             Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────
FAILED   not_null:order_id                                      75%       100%         1
         order_id has no missing values
         1 of 4 rows are missing order_id
FAILED   between:quantity                                       75%       100%         1
         quantity is between 1 and 100
         1 of 4 values are outside [1, 100]; values
         range from 1 to 250
FAILED   in_set:status                                          75%       100%         1
         status is one of 'new', 'paid', 'shipped'
         1 of 4 values are not in the set

Run
  Run ID            eb1c04b1-4027-447a-8101-1ae8aa752436
  Started at        2026-10-20T01:44:32+00:00
  Duration          0.01 s
  Runtime           polars
  Quollara version  0.1.0
```

## Sources

A source says where data lives. Creating one reads nothing; each run reads it
as a snapshot, so a run always checks the data as it is then.

Formats say how the acquired bytes become a table. `qa.formats.Csv` and
`qa.formats.Parquet` are reusable readers shared by file and CKAN sources.

### Data in memory

`InMemory` takes a dict of columns, a pyarrow table, or a DataFrame from any
library that exports Arrow. It converts your object on each run, without
copying it where the layout allows.

```python
orders = qa.sources.InMemory({"order_id": [1, 2, 3]}, name="orders")
```

### Files

`File` reads a local path or an `http(s)` URL, as CSV or Parquet. The format
comes from the extension, or from `format=`.

```python
import pyarrow as pa

orders = qa.sources.File("orders.csv", schema={"quantity": pa.int64()})
```

The same settings can be packaged in a reusable format reader:

```python
csv = qa.formats.Csv(schema={"quantity": pa.int64()}, null_values=["NA"])
orders = qa.sources.File("orders.csv", format=csv)
parquet = qa.sources.File("orders.parquet", format=qa.formats.Parquet())
```

Existing CSV keywords remain shorthand for a reader. When passing a reader
object, put all parsing settings on that object; mixing it with source-level
`schema`, `null_values`, `delimiter`, or `encoding` raises an error.

- **CSV columns are text unless you declare them** in `schema`, so values
  arrive exactly as written: `01234` stays `01234`. A range check on a text
  column is an `ERROR` naming the column and its type, such as
  `between cannot compare col('quantity') (string) with 1 (integer)`; declare
  the column's type in `schema=`.
- **A value its declared type cannot hold** sets only that column aside: it
  is read as text, the checks that read it are `ERROR`, and the report's
  Data section warns, such as "quantity was read as text: 'N/A' is not a
  valid int64". Every other check runs. A file whose structure is broken, such as
  rows of different widths, is not read at all.
- **Only empty fields are missing.** Add markers with `null_values=["NA"]`;
  what counts as missing is your call.
- **Other options:** `delimiter=";"` for other separators and an explicit
  `encoding="cp1252"` when a CSV uses that encoding. UTF-8 is the default;
  decoding errors are reported rather than replaced with guessed characters.
  Parquet files keep their own types.
- **ZIP archives:** use `member="requests.csv"` to select a file inside an
  archive. A ZIP containing exactly one file can select it automatically;
  multiple files require an explicit member. Quollara's own readers read no
  other compression; a custom reader given as `format=` gets compressed bytes
  as they are.
- **Each run copies the file,** checks that it is complete and did not change
  while it was read, and records its location, modification time, and
  SHA-256.

```python
archived = qa.sources.File(
    "requests.zip", member="requests.csv", encoding="cp1252"
)
```

ZIP provenance identifies the archive and selected member. Its fingerprint is
the original archive's SHA-256; snapshot details retain the member fingerprint
and the decoding/parsing options used.

CSV reading is strict: an unreadable CSV produces a source error. For rows
with the wrong number of fields, the error counts them and gives their row
numbers, without their values. Reporting malformed records separately is
outside the current built-in checks.

### CKAN open-data portals

<!-- skip: needs the network -->
```python
portal = qa.sources.Ckan("https://ckan.example.org")
portal.resources("orders")    # what a dataset offers, with IDs
orders = portal.resource("resource-id", name="orders")
```

- **Datastore tables** default to a CKAN reader that applies the portal's
  declared types and removes its synthetic `_id` column. It composes the same
  CSV reader used for files. The source checks counts before and after the
  dump against the parsed table's row count to verify read completeness.
- **An explicit reader** controls interpretation of that same dump. For example,
  `format=qa.formats.Csv()` preserves `_id` and reads text unless types are
  explicitly supplied. It does not switch to the original uploaded file.
- **File resources** use the same format readers as `File`: identical payload
  bytes and resolved options produce identical tables and parsing outcomes.
- **The limit:** CKAN offers no snapshot of a table, so a replacement that
  keeps the same row count during a read cannot be detected. A file resource
  is a true snapshot.

<!-- skip: needs the network -->
```python
remote = portal.resource("resource-id", format=csv)
downloaded = qa.sources.File("downloaded.csv", format=csv)
```

CKAN's existing default maps `numeric` to Float64, which can round exact large
values. A column with a value Float64 would change is read as text instead,
and its checks are `ERROR`, as for any value its type cannot hold. Declare an
appropriate decimal type with `schema=` when exact numeric precision is
required, or use an explicit `Csv()` reader to preserve the text.

### Native BigQuery tables

Install the optional client libraries with `uv add 'quollara[bigquery]'`.
For local Python access, configure Application Default Credentials using
`gcloud auth application-default login`.

<!-- skip: needs Google Cloud credentials and the network -->
```python
from quollara.runtimes.bigquery import BigQueryRuntime

words = qa.sources.BigQuery(
    project="your-execution-project",
    location="US",
    maximum_bytes_billed=50 * 1024**2,
).table(
    "bigquery-public-data.samples.shakespeare",
    order_by=["corpus", "word"],
)
suite = qa.Suite(
    "words",
    dataset=words,
    checks=[qa.rules.NotNull("word"), qa.rules.Unique("word")],
)
failures = qa.export.Parquet("word_failures.parquet", limit=5)
result = qa.run(suite, runtime=BigQueryRuntime(), failing_rows=failures)
```

The source accepts fully qualified **native tables**. Every query of a run
reads the table as it was at one server timestamp, through BigQuery's time
travel, so the run copies nothing. The source verifies that table metadata
did not change while the timestamp was taken. Declared decimal precision and
scale are preserved separately from query-result metadata. The source table
is never downloaded to run checks; scalar results and requested failing rows
are returned. Files, views, external tables, and automatic uploads are outside
this source's current capabilities. A suite's `where=` is applied as the table
is read, so BigQuery prunes the partitions it rules out, and a table that
requires a partition filter can be checked with one.

Rules, `where=`, results, and export destinations have the same interfaces as
with Polars. The runtime implements the IR's null, NaN, exact arithmetic, and
mean-accuracy semantics. Unsupported types or expressions produce explicit
errors for affected checks. Unparameterized BIGNUMERIC, GEOGRAPHY, JSON, and
INTERVAL have no supported exact logical mapping in this release; requesting
evidence containing unsupported columns reports an export error.

`order_by` names source columns that order evidence. Choose a unique
ordering key for repeatable evidence across runs. Without ordering, the
selected evidence has a stable order only within its run.
Identical source rows stay separate; one row failing several checks is
captured once with its check memberships. A destination's limit applies per
check, while metrics always describe the entire applicable dataset. `None`
captures all matching rows and materializes that evidence in client memory.

Evidence transfer and destination writes finish before the read is
released. Transfer failures preserve completed check outcomes and appear
in `result.failing_rows.error`. A release failure also preserves completed
results and is recorded as a runtime error. Reports remain independent of
BigQuery and never contain the failing rows themselves.

`maximum_bytes_billed` caps **each job**, rather than the whole run. It
defaults to one GiB; `timeout` defaults to 60 seconds. A run sends one job to
read the server's time, one for all its checks, whatever their `where=`
conditions, and one to transfer failing rows when a destination asks for
them. Each job bills the columns it reads: the checks read the columns they
use, and the transfer reads every column of the rows it returns. Query jobs execute in the
configured project/location. You can provide an existing Google BigQuery
`client=`; caller-owned clients are not closed. Otherwise the source owns
its client and discovers credentials from the environment when read.

The runnable example and retained live evidence are in
[`examples/bigquery/`](examples/bigquery/README.md).

### Native Spark DataFrames

Use an existing classic PySpark 4.0.x session and a batch DataFrame. Spark
owns readers, connectors, credentials, storage options, and distributed
execution. Quollara runs the same IR-defined checks in that application.

```python
from quollara.runtimes.spark import SparkRuntime

frame = spark.read.parquet("/data/orders")  # or any configured Spark reader
suite = qa.Suite(
    "orders",
    dataset=qa.sources.SparkDataFrame(frame, name="orders", order_by=["order_id"]),
    checks=[qa.rules.NotNull("order_id"), qa.rules.Between("amount", low=0)],
)
failures = qa.export.Memory(limit=100)
result = qa.run(suite, runtime=SparkRuntime(), failing_rows=failures)
qa.report.show(result)
```

Install `quollara[spark]` when PySpark is not already supplied by your
environment. The source retains one native materialized read through checks
and export, then releases its resources without stopping your SparkSession.
Input rows remain in Spark. Selected failing rows still collect to Arrow on
the driver, so use an export limit for large data. Spark Connect and streaming
are outside this first integration.

### Native SQL Server tables

Install `quollara[sqlserver]` and use a SQL Server 2019 or 2022 table directly:

```python
import os

from quollara.runtimes.sqlserver import SQLServerRuntime

source = qa.sources.SQLServer(
    connection_string=os.environ["QUOLLARA_SQLSERVER_CONNECTION_STRING"],
)
suite = qa.Suite(
    "orders",
    dataset=source.table("orders", schema="dbo", order_by=["order_id"]),
    checks=[qa.rules.NotNull("order_id"), qa.rules.Between("amount", low=0)],
)
result = qa.run(
    suite,
    runtime=SQLServerRuntime(),
    failing_rows=qa.export.Memory(limit=100),
)
qa.report.show(result)
```

Use a Microsoft `mssql-python` connection string that selects the database.
For example, `Server=tcp:sql.example.com,1433;Database=warehouse;UID=reader;`
`PWD=...;Encrypt=yes;TrustServerCertificate=no`. Keep credentials outside code.
The driver's [installation instructions](https://learn.microsoft.com/en-us/sql/connect/python/mssql-python/installation)
describe required system libraries. Alternatively, supply `connect=` with a
factory returning a **new dedicated connection** for each read; Quollara owns
and closes that connection. `timeout=` defaults to 60 seconds for login and
statements; a factory controls its own login timeout.

The database must have `ALLOW_SNAPSHOT_ISOLATION ON`, configured by its
administrator. The reader needs permission to select the table and see its
column metadata. Each run holds one SNAPSHOT transaction from reading the
table's metadata until its export finishes, and checks and exports from the
table itself, as of the transaction's start: nothing is copied. Other sessions
keep writing, unblocked; `tempdb` holds the earlier versions of the rows they
change, until the run ends. If an error ends the transaction, or the table's
columns change during the run, the run fails rather than read outside its
snapshot. Source tables are not modified. Only scalar results and selected failing
rows cross to Python; failing rows use the usual Arrow export boundary. Input
loading is an explicit operation outside the runtime. File and in-memory
datasets cannot bind to `SQLServerRuntime`.

Use a unique `order_by` key for repeatable evidence samples. Without one, row
identities are stable within the run, with arbitrary order between runs.
Column types come from SQL Server's declared schema, including empty tables
and all-null columns. Strings use exact Unicode semantics, independent of the
database's case, accent, and trailing-space comparison rules.

Supported operations include null checks, comparisons, membership, ranges,
Boolean expressions, duplicate detection, addition, string length, strict ISO
date validation, and scalar counts, distinct counts, extrema, and means.
Unsupported operations produce check errors while independent checks continue;
the runtime never silently substitutes SQL Server semantics or executes locally.
In particular, regular expressions, nested values, and timezone-aware values
are outside this release. `datetime2` and `time` support at most six fractional
digits; legacy `datetime`, `datetimeoffset`, seven-digit temporal precision,
XML, spatial, and variant types are reported as unsupported. Unrepresentable
numeric results are errors. Exporting a row with an unsupported type or invalid
Unicode fails explicitly and preserves the completed check results.

### Native Trino tables and views

Install `quollara[trino]` and select a relation already exposed by your Trino
server. Quollara leaves catalog, metastore, storage, and input loading to your
environment.

<!-- skip: needs a configured Trino server -->
```python
from trino.dbapi import connect
from quollara.runtimes.trino import TrinoRuntime

source = qa.sources.Trino(
    connect=lambda: connect(host="trino.example.com", port=443,
                            user="quality", http_scheme="https"),
)
orders = source.table("orders", catalog="lake", schema="sales",
                      order_by=["order_id"])
result = qa.run(
    qa.Suite("orders", dataset=orders, checks=[
        qa.rules.NotNull("order_id"), qa.rules.Between("amount", low=0),
    ]),
    runtime=TrinoRuntime(),
    failing_rows=qa.export.Memory(limit=100),
)
qa.report.show(result)
```

The factory must return a new dedicated autocommit connection for each read;
Quollara closes it. Configure authentication, TLS and HTTP request timeouts
there. The source's `timeout` defaults to 60 seconds **per server query**.

A table in an Iceberg or Delta Lake catalog is read in place: the run reads
its current version once and pins every query to it (`FOR VERSION AS OF`), so
nothing is copied and later writes don't change the run.

Any other relation, including views and tables of other connectors, has no
version to pin. Its run holds a copy instead, made with `CREATE TABLE AS
SELECT` in a working location you configure with `working_catalog=` and
`working_schema=`, and dropped afterwards. Both must already exist. The
working catalog must support lossless CTAS of the source's column types, and
the schema must allow create, select and drop. Without them, such a relation
cannot be read; Quollara does not create them. The copy holds every source
column, and every row unless the suite has a `where=`, which copies only the
rows it selects. It needs storage in proportion to what it holds. A check's
`where=` and evidence limits do not reduce it. The input connector's consistency
guarantees apply while the copy is made; Quollara does not claim an atomic
snapshot across catalogs. Interrupted processes can leave `_quollara_read_*`
tables for administrators to clean up after confirming their runs are no
longer active.

A unique `order_by` key makes evidence samples repeatable across runs;
otherwise order is fixed only within the run.

Only metadata, scalar results and selected failing rows reach Python. Checks
never download the input to Arrow or fall back to local execution. Failing
rows use the existing Arrow export boundary, so set a limit for large data.
Files and in-memory datasets cannot bind to `TrinoRuntime`.

The dialect implements portable null/NaN comparisons, exact checked addition,
scopes, duplicate detection, strict regex/date validation, nested ROW/ARRAY
expressions, and aggregate/mean semantics. Unsupported types affect only checks
that use them; evidence containing such columns reports an export error.
Supported declared types include booleans, integers, REAL/DOUBLE, VARCHAR,
VARBINARY, DECIMAL up to precision 38, DATE, TIME without a time zone and
TIMESTAMP with or without a time zone at precision up to six, plus supported
ROW/ARRAY children. CHAR, MAP, JSON, UUID, intervals, TIME WITH TIME ZONE and
higher temporal precision are unsupported. Lossy working-table type mappings are
rejected during acquisition. This integration has been tested on Trino 484.

The local Toronto UAT deployment, loader, reproduction guide and evidence
are in the Git-ignored [`examples/trino/`](examples/trino/README.md) directory.

## Rules

The built-in rules are **row-level data checks**: they evaluate values in one
or more columns and can identify offending rows. A rule may compare rows to
reach that verdict; for example, `Unique` marks every row in a duplicate group.
Checks on a dataset as a whole, such as requiring a minimum row count, and
checks on file structure are outside the current built-in rules. Row counts
remain available as result metadata and for source completeness verification.

| Rule | Checks that |
|---|---|
| `NotNull(column)` | the column has no missing values |
| `Unique(columns)` | each value, or combination of values, appears once |
| `Matches(column, pattern)` | values match a regular expression |
| `InSet(column, values)` | values are among the allowed ones |
| `Between(column, low=, high=)` | values are within the bounds (either may be omitted) |
| `Satisfies(condition)` | every row satisfies a condition, such as one column against another |

- **Tolerance:** `mostly=0.98` passes if at least 98% of values pass.
- **Missing values:** a rule skips the rows where its column is missing:
  they neither pass nor fail, and the percentage covers the other rows.
  Every report says how many rows a check skipped, and which column was
  missing. `NotNull` is the rule that requires a value.
- **Warnings:** `severity=qa.Severity.WARN` reports a violation as `WARNED`,
  and the run still passes.
- **Names:** each check gets an ID such as `between:quantity`. Use `name=` to
  give two checks on the same column distinct IDs.
- **Descriptions:** `description="sku is a catalog code"` says what a check
  means in your words. Reports show it instead of the generated sentence,
  which can hold a long pattern; the JSON report keeps that sentence as the
  check's `definition`.
- **Patterns** use a regular-expression subset that every engine interprets
  the same way. They search anywhere in the value, so anchor them with `^…$`.
  `\d`, `\w`, `\s`, their uppercase forms, word boundaries, named characters,
  octal escapes, inline comments, `{,3}`, and the case-insensitive and
  verbose flags are refused because engines interpret them differently, as
  are a `[` and the pairs `&&`, `--`, `~~` and `||` inside a set. Write
  explicit sets such as `[0-9]`, cases such as `[Ww]omen`, `{0,3}`, and
  `\[` for the character `[` inside a set. The allowed inline flags are `m`
  and `s`. To lay out a long pattern, join Python strings, each with its own
  comment.
- **Numbers in checks** are read as values of the column's number type:
  `5.0` means `5` for an integer column, and `0.01` means decimal `0.01`
  for a decimal column. A value that cannot be read exactly is an `ERROR`.
  Two columns or expressions of different number types cannot be compared;
  declare one type for both, for example with `schema=`.

### Nested structs and lists

Use explicit field and list access to build checks inside typed structures:

```python
email = ir.col("customer").field("contact").field("email")
items = ir.col("order").field("items")
quantity = items.list_get(0).field("quantity")

checks = [
    qa.rules.Satisfies(email.is_not_null(), name="contact_email"),
    qa.rules.Satisfies(items.list_len().gt(0), name="has_items"),
    qa.rules.Satisfies(quantity.gt(0), name="first_quantity"),
]
```

Field and element selections compose recursively through structures the
source and runtime can represent. The SDK imposes no fixed one- or two-level
navigation limit. Engine and source schema limits still apply;
[BigQuery supports up to 15 nested record levels](https://docs.cloud.google.com/bigquery/docs/nested-repeated).

Names are literal: `col("customer.email")` selects that root column name;
`col("customer").field("email")` selects a struct field. A missing or
ambiguous schema field is a type error. Declare a struct/list type when a
column contains only untyped nulls.

`list_len()` returns Int64, zero for an empty list and null for a missing
list; null elements count toward its length. `list_get(0)` selects the first
element, and `list_get(-1)` the last. Indices must fit signed Int64. Missing
parents, null elements, and out-of-range indices produce null. Subsequent
field and element selections keep that null. To require a value, use
`Satisfies(selection.is_not_null())`; other undecidable conditions skip it.

Selections retain the leaf's exact declared type, including decimal precision
and scale and timestamp timezone/unit. Polars, BigQuery, Spark and Trino
implement the same IR operations; SQL Server has no struct or list columns.
Reports identify missing selections, and exports retain the
original parent rows and nested schema. Several checks using the same root
column need distinct `name=` values, as with other `Satisfies` checks.

Use `list_all` and `list_any` to check every element without selecting a
particular index:

```python
all_positive = items.list_all(lambda item: item.field("quantity").gt(0))
any_positive = items.list_any(lambda item: item.field("quantity").gt(0))
strict = items.list_all(lambda item:
    item.field("quantity").is_not_null() & item.field("quantity").gt(0)
)
# Bindings compose through further lists and can refer to enclosing elements.
groups_valid = ir.col("groups").list_all(lambda group:
    group.field("items").list_any(lambda item:
        item.field("quantity").gt(group.field("minimum"))
    )
)
```

The callback constructs shared IR once; runtimes evaluate its predicate on data.
A missing list gives null. Empty lists give true for `list_all` and false for
`list_any`. For nonempty lists, false defeats null in `list_all`; true defeats
null in `list_any`. Otherwise a null element verdict makes the result null.
Use explicit presence checks, as in `strict`, to make missing quantities fail.
Every actual element is evaluated: an early verdict cannot hide arithmetic
errors in later elements. Parent columns and enclosing elements are available;
dataset window operations such as `is_duplicated` are invalid inside an element
predicate. They can be applied to the resulting parent-row verdict instead.

Each predicate produces one verdict per original row. Unknown verdicts are
reported as missing predicate inputs, and failing-row exports retain complete
parent rows. Polars uses native list evaluation for simple element predicates
and vectorized expansion/reduction for nested or correlated predicates;
BigQuery evaluates correlated array subqueries remotely. Costs grow with the
number of visited elements and predicate depth. Whole-collection comparison
and dynamic JSON/map access are not supported.

### Checks on some of the rows

`where=` limits any check to the rows a condition selects, like a filter:

```python
from quollara.core import ir

paid = ir.col("status").eq("paid")
paid_orders = qa.Suite(
    "paid orders",
    dataset=orders,
    checks=[
        qa.rules.NotNull("quantity", where=paid),
        qa.rules.Between("quantity", 1, 100, where=paid),
    ],
)
paid_result = qa.run(paid_orders)
paid_result.check("between:quantity").applies_to   # 2: the paid orders
```

- **The same check, on fewer rows:** the check runs as if the data held
  only the matching rows. `Unique` finds duplicates among those rows.
- **A row the condition cannot decide,** because a value it needs is
  missing, is left out, as with any filter. To require that value, add a
  `NotNull` check.
- **Reports say so:** the generated sentence ends with the condition in
  words ("quantity is between 1 and 100, where status is 'paid'"), and a
  note says "applies to 2 of 4 rows".
- **Conditions** compare with methods: `.eq()`, `.ne()`, `.lt()`, `.le()`,
  `.gt()`, `.ge()`, `.is_in()`, `.between()`, `.matches()`, `.is_null()`,
  and `.is_not_null()`, joined with `&` (and) and `|` (or).
- The filter does not change the check's ID: the same check with two
  filters needs `name=`.

### A run on some of the rows

A suite's own `where=` checks only the rows it selects, such as today's
rows of a table that grows by a day at a time. The run then reads only
those rows, where the source can:

```python
from datetime import date

events = qa.sources.InMemory(
    {
        "event_id": [1, 2, 3, 3, None, 4],
        "day": [date(2026, 10, 26)] * 3 + [date(2026, 10, 27)] * 3,
    },
    name="events",
)


def daily_events(day: date) -> qa.Suite:
    return qa.Suite(
        "events",
        dataset=events,
        where=ir.col("day").eq(day),
        checks=[qa.rules.NotNull("event_id"), qa.rules.Unique("event_id")],
    )


today = qa.run(daily_events(date(2026, 10, 27)))
today.row_count   # 3: today's rows
today.where       # "day is 2026-10-27"
```

- **Every check runs as if the table held only those rows,** as if each
  had that `where=`. A check's own `where=` applies within them.
- **The whole table stays the default:** without `where=`, a run checks
  every row.
- **The date comes from your code,** usually your scheduler's run date.
  Quollara knows nothing of partitions or earlier runs.
- **The condition decides each row from that row alone,** so it can't use
  `is_duplicated`, which compares rows, or `+`, which can overflow. A
  condition that doesn't fit the data, such as one naming a missing
  column, is a read error: no check runs, and the result says why.
- **Reports say so:** the Data section shows `Rows  where day is
  2026-10-27`, and "Rows read" counts those rows.
- **What is read:** BigQuery reads only the partitions the condition
  selects, so tables that require a partition filter can be checked. Trino
  pins the selected rows of an Iceberg or Delta Lake version, or copies
  only those rows. SQL Server and Spark hold only those rows. Files, CKAN
  and in-memory data are still read whole, then filtered.

Checks that compare today's rows with earlier ones, such as "an ID is new
today", need the earlier rows read too. Run them in a second suite over a
wider range of days:

```python
from datetime import timedelta

run_date = date(2026, 10, 27)
is_today = ir.col("day").eq(run_date)
recent = qa.Suite(
    "events across days",
    dataset=events,
    where=ir.col("day").ge(run_date - timedelta(days=90)),
    checks=[
        qa.rules.Satisfies(
            ~is_today | ~ir.is_duplicated(ir.col("event_id")),
            name="new_ids_are_new",
        )
    ],
)
qa.run(recent).check("new_ids_are_new").failing_count   # 1: today's 3
```

### Conditions across columns

`Satisfies` checks a condition of your own, for what a column rule can't
say, such as one column against another:

```python
from datetime import date

shipments = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3],
        "created_at": [date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 3)],
        "shipped_at": [date(2026, 10, 2), date(2026, 10, 1), None],
    },
    name="shipments",
)
shipped_after = qa.rules.Satisfies(ir.col("shipped_at").ge(ir.col("created_at")))
shipped = qa.run(qa.Suite("shipments", dataset=shipments, checks=[shipped_after]))
shipped.check(shipped_after).failing_count   # 1: order 2 shipped before it was made
shipped.check(shipped_after).skipped         # 1: order 3 has not shipped yet
```

- **Missing values** follow the same policy: a row the condition can't
  decide is skipped, and the report names the column that was missing.
- **The description** says the condition in words, "shipped_at ≥
  created_at", or shows it as code when it is not simple.
- **`where=` and `mostly=`** work as for every rule.

### Calendar dates and arithmetic

Calendar validity checks more than a regular expression's shape. An invalid
non-null date is a failure; an actual null is skipped and can be checked with
`NotNull`. The initial format is strict `%Y-%m-%d`, including leap-year rules.

```python
dates = qa.sources.InMemory(
    {"evaluated_on": ["2024-02-29", "2025-02-30", None]}
)
valid_date = qa.rules.Satisfies(ir.col("evaluated_on").is_valid_date())
date_result = qa.run(qa.Suite("dates", dataset=dates, checks=[valid_date]))
assert date_result.check(valid_date).failing_count == 1
assert date_result.check(valid_date).skipped == 1
```

Addition stays in the portable expression plan, so a row-level reconciliation
can be checked without adding a derived column to the source:

```python
scores = qa.sources.InMemory(
    {"current": [85, 91], "proactive": [64, 91], "reactive": [0, 0]}
)
reconciles = qa.rules.Satisfies(
    ir.col("current").eq(ir.col("proactive") + ir.col("reactive"))
)
score_result = qa.run(qa.Suite("scores", dataset=scores, checks=[reconciles]))
assert score_result.check(reconciles).failing_count == 1
```

`+` and `.add()` accept compatible signed integer, floating-point or decimal operands;
mixed numeric families are rejected. Integer addition is checked for signed
64-bit overflow. Decimal128 addition requires matching non-negative scales and
enough precision for an additional carry digit. Floating-point operands widen
to Float64 and follow IEEE arithmetic. Null operands produce null.

**Numbers.** Integers and decimals are exact within their supported ranges.
Floats follow IEEE 754 arithmetic, so `0.1 + 0.2` is not `0.3`. Comparisons
use the stored values, with no hidden tolerance; NaN equals NaN and sorts
above other numbers. Only a mean is approximate: its allowed error grows
with the number of values and their average magnitude, as `ir.Mean` defines.
Errors are usually confined to the last few digits, but large positive and
negative values can cancel and lose a small average entirely.
Use an explicit tolerance for floats:

```python
reconciles = qa.rules.Satisfies(
    (ir.col("subtotal") + ir.col("tax")).near(ir.col("total"), within=0.005)
)
```

Row-level `.near()` accepts floating-point values only. Use decimal columns
and `.eq()` for amounts whose arithmetic must be exact.

`ir.count_true(predicate1, predicate2, ...)` counts true predicates across the
current row; false and null predicates contribute zero. This is distinct from
`ir.count_where(predicate)`, which aggregates across rows. Use completeness
checks separately when an unknown predicate must not be ignored.

## Results

```python
check = result.check("between:quantity")
check.status          # Status.FAILED
check.observed        # 0.75: the share of values that passed
check.failing_count   # 1
check.skipped         # 0: rows left out because quantity was missing
check.message         # '1 of 4 values are outside [1, 100]; values range from 1 to 250'

result.snapshot       # where the data came from, when, and its fingerprint
result.passed         # False
```

- **Statuses:** `PASSED`; `WARNED` and `FAILED`, the data broke a rule;
  `ERROR`, the check could not decide, for example on a missing column;
  `NOT_RUN`, no check ran because the data could not be read or the runtime
  failed.
- **`run()` never raises** for problems with the data or the source: they
  become results. In a pipeline, `result.raise_for_failures()` raises if any
  check did not pass, or a run-level operation failed.
- **Run-level errors:** `read_error` says why the data could not be read,
  and `runtime_error` why the runtime failed after reading; `failing_rows`
  says where the failing rows went, how many, or why they could not be
  written. Any of these makes the run `ERROR`, even for an empty suite or a
  suite with only aggregate checks, while the checks keep their own results
  and `status_counts` counts only theirs.
- **Completion timing:** `finished_at` and `duration` include the requested
  destination write, whether that write succeeds or fails.

## Reports

```python
qa.report.show(result)              # the terminal, a log, or the HTML report in a notebook
text = qa.report.to_text(result)    # the same, as plain text for a logger
data = qa.report.to_json(result)    # a versioned JSON document
page = qa.report.to_html(result)    # one self-contained HTML page
```

- **Read top to bottom:** the suite and its status, then labeled sections:
  Summary, Data, Checks, Failing rows, and Run. Each problem is shown once,
  in the section it concerns: a read error under Data, a failed write under
  Failing rows, a runtime failure under Run.
- **Observed and Required:** a share is shown as a percentage, and what a
  check required as a range, such as `≥ 98%`, `10 to 20`, or `100%`.
- **Skipped rows:** a check that left rows out because a value was missing
  says so under its description, such as `177 rows skipped: status is
  missing`, whether it passed or not.
- **In a notebook,** a result alone in a cell shows the HTML report.
- **The JSON document** is the record to keep or send on. Each observed
  value, and each end of a required range, comes with its type, such as
  `"date"` or `"decimal"`, so values that JSON holds as strings decode the
  same way everywhere.
- **The HTML page** loads nothing and runs no JavaScript, so you can attach or
  archive it.
- **Links:** the snapshot's source and the failing rows' location are links
  in terminals and HTML.

## Failing rows

Reports hold no rows, though they can show a single value, such as a
column's largest. To act on the rows themselves, pass a destination:

```python
failures = qa.export.Memory(limit=100)
result = qa.run(suite, failing_rows=failures)

failures.all()                          # every failing row once, with the checks it failed
failures.for_check("between:quantity")  # one check's failing rows
```

```python
qa.run(suite, failing_rows=qa.export.Parquet("failures/orders.parquet"))
```

<!-- skip: needs object storage -->
```python
qa.run(suite, failing_rows=qa.export.ParquetDataset("s3://lake/quality/orders/"))
```

- **`Parquet`** writes one file, replaced by each run that saves.
- **`ParquetDataset`** adds a partition per run, such as
  `run_date=2026-10-20/run_id=…/`, which lake engines read as one table across
  runs. A `_manifest.json`, written last, marks a run's partition as
  complete.
- **Every file** records which run and which snapshot its rows came from,
  with the same fields as the JSON report, joined on `run_id`.
- **Locations:** local paths, or `s3://`, `gs://`, and `abfs://` with
  credentials from the environment; or pass `filesystem=` a configured
  `pyarrow.fs.FileSystem`.
- **A failed write is not silent:** the run becomes `ERROR`, and the report's
  Failing rows section says why. The checks keep their results.
- **A run that read nothing writes nothing:** the rows an earlier run saved
  stay as they were.
- **A column Parquet cannot hold,** such as an interval, is left out of the
  saved rows, and recorded in the file's provenance and as a warning in the
  report's Failing rows section. Run-end encoded columns are saved decoded.

If your data already has a column named `run_id`, give the export's partition
metadata a different name. The original data columns and the report's logical
`run_id` stay unchanged:

```python
destination = qa.export.ParquetDataset(
    "failures/orders/",
    partition_names={"run_id": "quollara_run_id"},
)
```

This writes directories such as
`run_date=2026-10-20/quollara_run_id=…/`. `partition_names` can rename any
selected `partition_by` key (`suite`, `dataset`, or `run_date`) and the
mandatory `run_id`. Names must be distinct, start with an ASCII letter, and
contain only ASCII letters, digits, or underscores. They must not clash with
the written data columns.

The root's `_quollara_dataset.json` reserves the effective partition layout;
every writer to that root must use the same keys, order, and names. The
mapping is also recorded in each run's manifest and Parquet metadata. To
change an established layout, use a new root. A root that already holds files
but no `_quollara_dataset.json` is refused: write to a new or empty root.

Serialize the first write to a new root: Arrow's filesystem API has
no portable conditional-create operation to coordinate concurrent setup.
After setup, the layout is immutable. Its reservation remains even if a run
fails; the failed run's partial partition is removed as before.

## In pipelines

Define suites where your scheduler imports them: sources read nothing until
a run. Run inside a task, write the report to its log, and call
`raise_for_failures()` so failures fail the task. Quollara never retries;
your scheduler does.

Whatever collects the log, the report is plain text there: `show()` writes
color only to a terminal, and the same text as `to_text()` everywhere else,
with no padding at the ends of lines. To send it through a logger instead:

```python
logger.info("%s", qa.report.to_text(result))
```

## Custom rules

A rule is a frozen dataclass that asks for aggregations and decides from
their values. Quollara computes them, on any runtime, together with every
other check:

```python
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule, Unit


@dataclass(frozen=True)
class Positive(Rule):
    """Every value of a column is greater than zero; nulls are not judged."""

    rule_type: ClassVar[str] = "positive"
    column: str

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"not_positive": ir.count_where(ir.col(self.column).le(0))}

    def failing_rows(self) -> ir.Expr:
        return ir.col(self.column).le(0)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        bad = values["not_positive"]
        return Outcome.within(
            bad, maximum=0, unit=Unit.COUNT, failing_count=bad,
            message=f"{bad} values are not positive",
        )

    def describe(self) -> str:
        return f"{self.column} is greater than zero"


result = qa.run(qa.Suite("orders", dataset=orders, checks=[Positive("order_id")]))
```

`Outcome.within()` decides by a range, so reports show it beside the observed
value, here `≤ 0`; `Outcome.passed_if()` takes any other condition.
For a numeric target with an absolute tolerance, use
`Outcome.near(average, 61800666026.49, within=0.005)`. It builds the inclusive
range `61800666026.485 to 61800666026.495` from the numbers' decimal text.
Neither `Outcome.within()` nor an equality comparison adds a tolerance.

- **Comparisons are methods:** `.eq()`, `.ne()`, `.lt()`, `.le()`, `.gt()`,
  and `.ge()`. Python's `==` compares two expressions as values and gives
  a bool, so a suite rejects a rule built with it, saying to use `.eq()`.
- **Skipped rows:** a rule that skips rows for a missing value reports them
  with `skipped=` and `missing_columns=` on its outcome, and reports show
  them as the built-in rules' are.

## Testing your checks

`qa.testing.evaluate` tries a check on a few rows you write, and shows
what it does with each one, before any real data:

```python
paid = ir.col("status").eq("paid")
tried = qa.testing.evaluate(
    qa.rules.Satisfies(ir.col("amount").gt(0), where=paid),
    [
        {"status": "paid", "amount": 0.0},
        {"status": "paid", "amount": None},
        {"status": None, "amount": None},
        {"status": "paid", "amount": 40.0},
    ],
)
print(tried)
```

```text
amount > 0, where status is 'paid'

row  status  amount  verdict
0    'paid'  0.0     fails
1    'paid'  —       skipped: amount is missing
2    —       —       out of scope
3    'paid'  40.0    passes

The check fails on these rows: 1 of 2 rows do not satisfy it
```

Row 1 shows that a missing amount is skipped, not failed. If it should
fail, add `NotNull("amount", where=paid)`, and try that too.

The quick test computes the exact mean of the stored values, rounded once
to a float. A run's mean may differ in its last digits within `ir.Mean`'s
accuracy; cancellation can make the difference large relative to a small
mean. A check with bounds tighter than that accuracy can therefore pass in
the quick test and fail in a run. Choose a tolerance suited to your data.

- **Verdicts:** a row is out of scope where `where=` does not select it.
  Otherwise it fails, is skipped because a value the check needs is
  missing, or passes. A custom rule that only evaluates aggregate metrics
  gives no row verdicts; the last line says what it decided.
- **In tests:** `tried.failing` and `tried.skipped` are row positions,
  and `tried.passed` the outcome, so `assert tried.failing == (0,)` pins
  what a check means. In a notebook, the result shows as a table.
- **Types:** rows are typed as `InMemory` types a dict, so a column of
  only `None` has no type, and a key a row leaves out is missing in that
  row. Declare types to match your data with
  `schema={"created_at": pa.date32()}`, or pass a pyarrow `Table`. A
  check that cannot run on those types raises the error a run reports.
- **No engine:** it computes with Quollara's definition of each
  expression, in plain Python, so it shows what every runtime must
  compute. That suits a few example rows; use `qa.run` for data.

## Examples

- [`examples/toronto_business_licences.py`](examples/toronto_business_licences.py)
  checks the City of Toronto's business licences from its open-data portal,
  with patterns it defines itself. The
  [notebook](examples/toronto_business_licences.ipynb) walks through it.
- [`examples/airflow_dag.py`](examples/airflow_dag.py) runs a suite in a
  scheduled task.

## License

Quollara is licensed under the [Apache License 2.0](LICENSE).

## Development

The modules follow the acquisition and interpretation boundary:

```text
quollara/
  core/format.py         Format protocol and ReadResult (table, details)
  core/dataset.py        Dataset and Snapshot contracts
  core/sql.py            Contracts between SQL sources and SQL runtimes
  formats/
    csv.py              CSV table settings and reading
    parquet.py          Parquet reading
    _common.py          Checks shared by readers of uncompressed payloads
  sources/
    file.py             Local/HTTP file acquisition
    memory.py           Data already in memory
    bigquery/           Native tables, declared types, stable remote reads
    spark/              Native DataFrames, in the caller's Spark session
    sqlserver/          Native tables, read in a held snapshot transaction
    trino/              Native tables and views, pinned to a version or copied
    ckan/
      _portal.py        CKAN discovery, acquisition, and consistency checks
      _datastore.py     CKAN's default datastore interpretation
    _fetch.py           Verified byte retrieval
    _payload.py         Archive selection and shared read pipeline
    _reading.py         Format selection and shorthand option resolution
  runtimes/
    polars/             Checks on snapshots, in this process
    bigquery/, spark/,  Checks inside each engine: its name and SQL dialect
    sqlserver/, trino/
    _sql/               The compiler and execution the SQL runtimes share
```

Sources depend on formats and core. Formats depend on core and never contact
source systems. Rules and runtimes remain independent of both. Import-linter
checks these boundaries. Custom readers implement `core.format.Format` and
return a `ReadResult` containing the parsed table and interpretation details.

Requires [uv](https://docs.astral.sh/uv/).

```sh
uv sync                              # create the environment
uv run pre-commit install            # install the git hooks
uv run pytest                        # fast test suite
uv run pytest -m bigquery            # one integration's tests, by its name
uv run pytest --live -m live         # tests that need the network or a running service
uv run pre-commit run --all-files    # all checks
```

Live tests run only with `--live`, so `-m bigquery` alone never starts a
billed job. The shared conformance suite runs on Polars and on a local Spark
session by default. Trino and SQL Server join the live tests when
`QUOLLARA_TRINO_HOST` and `QUOLLARA_SQLSERVER_CONNECTION_STRING` are set.
BigQuery jobs are billed, so its suite runs only when
`QUOLLARA_BIGQUERY_CONFORMANCE=1` is set beside `QUOLLARA_BIGQUERY_PROJECT`.
