# Quollara

Quollara is a Python SDK for checking data quality. Its built-in rules check
individual rows using one or more columns and identify the rows that fail.
You declare checks in Python, run them on data from anywhere, and get results
you can trust: every check either computes exactly what you declared, or
reports an `ERROR` that says why.

- **A library, not a service.** It runs in notebooks, scripts, pipelines,
  and scheduled jobs.
- **Every run records its read.** The record says where the data came from,
  when it is as of, how it was held, and what its fingerprint covers where
  one is available. Each source states the limits of its consistency.
- **Nothing is guessed.** CSV columns are text unless you declare their
  types, and only empty fields are missing values.
- **Reports for people and machines:** the terminal, HTML, notebooks, and
  versioned JSON.
- **See failing rows in memory:** request them explicitly, with a limit
  per check. Results and reports hold no rows, though they can show a
  single value, such as a column's largest.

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
  Suite version     cabb752f7ae6

Data
  Dataset           orders
  Source            in-memory dict
  Source kind       in memory
  Data as of        2026-10-20T01:44:32+00:00
  Fingerprint       unavailable
  Consistency       shared memory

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
- **A value its declared type cannot hold makes only its row invalid.**
  Every column is read as text, exactly as written, and a run reads each
  declared column as its type, by Quollara's own rules
  (`quollara.core.parse`), which accept what Arrow's CSV reader accepts for
  valid data. Each value is missing (empty, or in `null_values=`), valid, or
  invalid. A check counts the rows with an invalid value it reads as
  `invalid`, and judges every other row. The run has one warning per
  column, with the counts in `details`, such as "2 of 5 values in quantity
  are not a valid int64. If one marks a missing value, list it in
  null_values=; otherwise fix the data." No value is quoted in the result
  or a report; `failures.invalid(check)` gives the rows as written. A file
  whose structure is broken, such as rows of different widths, is not read
  at all.
- **Declared types:** integers, floats, `decimal128`, `bool`, `date32`,
  timestamps (with or without a time zone), times and text. Any other type
  is refused when the reader is made. Failing rows are the rows as read,
  so declared columns hold their text.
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
- **Each run copies the file** and checks completeness; local files are also
  checked for changes in size and modification time while copied. The record
  includes its location, modification time, copy time, and SHA-256. A complete
  HTTP download does not establish the publisher's transaction boundary.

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
values. A value Float64 would change is invalid, as any value its type cannot
hold is, and the warning says how to declare the column's type. Declare an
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
failures = qa.FailingRows(limit=5)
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
requires a partition filter can be checked with one. Without one, the run
stops while reading, before any query, and names the column to filter on.

Rules, `where=`, results, and failing-row views have the same interfaces as
with Polars. The runtime implements the IR's null, NaN, exact arithmetic, and
mean-accuracy semantics. Unsupported types or expressions produce explicit
errors for affected checks. Unparameterized BIGNUMERIC, GEOGRAPHY, JSON, and
INTERVAL have no supported exact logical mapping in this release; failing
rows with unsupported columns cannot be loaded, and the run says so.

`order_by` names source columns that order evidence. Choose a unique
ordering key for repeatable evidence across runs. Without ordering, the
selected evidence has a stable order only within its run.
Identical source rows stay separate; one row failing several checks is
captured once with its check memberships. The view's limit applies per
check, while metrics always describe the entire applicable dataset. `None`
captures all matching rows and materializes that evidence in client memory.

Failing rows are transferred before the run cleans up its read. If the
transfer fails, or cleaning up does, the run is `ERROR` and `result.error`
says which; the checks keep their results either way. Reports remain
independent of BigQuery and never contain the failing rows themselves.

`maximum_bytes_billed` caps **each job**, rather than the whole run. A job
over the cap is refused and bills nothing; the run's error is
`limit_exceeded`, with the cap and the job's ID in `details`. The cap
defaults to one GiB; `timeout` defaults to 60 seconds. A run sends one job to
read the server's time, one for all its checks, whatever their `where=`
conditions, and one to transfer failing rows when the run asks for them.
Each job bills the columns it reads: the checks read the columns they use,
and the transfer reads every column of the rows it returns. Query jobs
execute in the configured project/location. You can provide an existing Google BigQuery
`client=`; caller-owned clients are not closed. Otherwise the source owns
its client and discovers credentials from the environment when read.

The runnable example and retained live evidence are in
[`examples/bigquery/`](examples/bigquery/README.md).

### Native Spark DataFrames

Use an existing classic PySpark 4.0.x session and a batch DataFrame. Spark
owns readers, connectors, credentials, storage options, and distributed
execution. Quollara runs the same IR-defined checks in that application.

<!-- skip: needs a caller-owned Spark session and input data -->
```python
from quollara.runtimes.spark import SparkRuntime

frame = spark.read.parquet("/data/orders")  # or any configured Spark reader
suite = qa.Suite(
    "orders",
    dataset=qa.sources.SparkDataFrame(frame, name="orders", order_by=["order_id"]),
    checks=[qa.rules.NotNull("order_id"), qa.rules.Between("amount", low=0)],
)
failures = qa.FailingRows(limit=100)
result = qa.run(suite, runtime=SparkRuntime(), failing_rows=failures)
qa.report.show(result)
```

Install `quollara[spark]` when PySpark is not already supplied by your
environment. The source retains one native materialized read through checks
and failing-row transfer, then cleans up its resources without stopping your
SparkSession. Input rows remain in Spark. Selected failing rows still collect
to Arrow on the driver, so set a failing-row limit for large data. Spark
Connect and streaming are outside this first integration.

### Native SQL Server tables

Install `quollara[sqlserver]` and use a SQL Server 2019 or 2022 table directly:

<!-- skip: needs a configured SQL Server and input table -->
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
    failing_rows=qa.FailingRows(limit=100),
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
table's metadata until its checks and any requested failing rows are done.
Checks and failing rows come from the table itself, as of the transaction's
start: nothing is copied. Other sessions keep writing, unblocked; `tempdb`
holds the earlier versions of the rows they change, until the run ends. If an
error ends the transaction, or the table's columns change during the run, the
run fails rather than read outside its snapshot. Source tables are not
modified. Only scalar results and selected failing rows cross to Python;
failing rows use the usual Arrow transfer. Input loading is an explicit
operation outside the runtime. File and in-memory datasets cannot bind to
`SQLServerRuntime`.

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
numeric results are errors. Transferring a failing row with an unsupported
type or invalid Unicode fails explicitly and preserves the completed check
results.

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
    failing_rows=qa.FailingRows(limit=100),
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
rows use the existing Arrow transfer, so set a limit for large data.
Files and in-memory datasets cannot bind to `TrinoRuntime`.

The dialect implements portable null/NaN comparisons, exact checked addition,
scopes, duplicate detection, strict regex/date validation, nested ROW/ARRAY
expressions, and aggregate/mean semantics. Unsupported types affect only checks
that use them; failing rows with such columns cannot be loaded, and the run
says so.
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
| `Absent(column)` | the column has no value, usually with `where=` |
| `Unique(columns)` | each value, or combination of values, appears once |
| `InSet(column, values)` | values are among the allowed ones; with several columns, combinations are |
| `NotInSet(column, values)` | values are none of the forbidden ones, such as placeholders; with several columns, combinations are |
| `Between(column, low=, high=)` | values are within the bounds; either may be omitted, and `include_low=False` or `include_high=False` leaves an end out |
| `Matches(column, pattern)` | text matches a regular expression |
| `NotMatches(column, pattern)` | text does not match a regular expression |
| `LengthBetween(column, low=, high=)` | text has a number of characters within the bounds |
| `DateFormat(column, format)` | text is a real date written in a format, such as `"%d/%m/%Y"` |
| `ColumnsAscending(columns)` | values never go down from one column to a later one, such as an order's timestamps |
| `ColumnsEqual(columns)` | the columns hold the same value |
| `SumEquals(columns, total)` | the columns add up to a column, or a number |
| `AllOrNone(columns)` | the columns are all present or all missing |
| `Satisfies(condition)` | every row satisfies a condition of your own, built with `ir` |

```python
from datetime import date
from decimal import Decimal

from quollara.core import ir

orders_today = qa.sources.InMemory(
    {
        "status": ["paid", "cancelled", "paid"],
        "cancel_reason": [None, "fraud", "fraud"],
        "created_at": [date(2026, 10, 1), date(2026, 10, 1), date(2026, 10, 2)],
        "shipped_at": [date(2026, 10, 3), None, date(2026, 10, 1)],
        "country": ["CA", "US", "CA"],
        "currency": ["CAD", "USD", "USD"],
        "subtotal": [Decimal("10.00"), Decimal("5.00"), Decimal("2.50")],
        "tax": [Decimal("1.30"), Decimal("0.65"), Decimal("0.33")],
        "total": [Decimal("11.30"), Decimal("5.65"), Decimal("2.84")],
    },
    name="orders",
)
order_checks = qa.Suite(
    "orders",
    dataset=orders_today,
    checks=[
        qa.rules.ColumnsAscending(["created_at", "shipped_at"]),
        qa.rules.SumEquals(["subtotal", "tax"], "total"),
        qa.rules.InSet(["country", "currency"], [("CA", "CAD"), ("US", "USD")]),
        qa.rules.Absent("cancel_reason", where=ir.col("status").ne("cancelled")),
    ],
)
[check.failing for check in qa.run(order_checks).checks]   # [1, 1, 1, 1]
```

- **Tolerance:** `mostly=0.98` passes if at least 98% of values pass.
- **Missing values:** a rule skips the rows where its column is missing:
  they neither pass nor fail, and the percentage covers the other rows.
  Every report says how many rows a check skipped, and which column was
  missing. `NotNull` is the rule that requires a value; `Absent` and
  `AllOrNone` judge missing values too, so these three skip nothing.
- **Across columns:** `ColumnsAscending` and `ColumnsEqual` compare every
  pair of values present, not only neighbours, so a missing value between
  two others leaves their pair judged; a row with fewer than two values
  is skipped. `SumEquals` skips a row missing any of its values.
- **Combinations:** `InSet` and `NotInSet` over several columns judge each
  row's combination. Two single-column checks would pass `("CA", "USD")`,
  since each value is allowed on its own.
- **Numbers:** comparisons use the stored values, with no tolerance.
  `SumEquals` adds integers and decimals exactly, and compares floats up to
  float rounding (see Numbers below); give `within=` where the data rounds
  too, such as a total kept to the cent.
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
from quollara.core import ir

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
Reports identify missing selections, and captured rows keep the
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
reported as missing predicate inputs, and failing-row capture keeps complete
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
today.slice       # {"day": date(2026, 10, 27)}: the rows asked for, as values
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
  column, stops the run while reading: no check runs, and `result.error`
  says why.
- **Reports say so:** the Data section shows `Rows  where day is
  2026-10-27`, and "Rows read" counts those rows.
- **The record says it as values:** when `where=` is a column equal to a
  value, or several joined with `&`, `result.slice` holds those values,
  such as `{"day": date(2026, 10, 27)}`, however the condition is written,
  and on every runtime, since it is read from the condition, not the data.
  It is kept when the data could not be read. A run of every row has `{}`;
  any other condition, such as a range, has None, and only its words.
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
qa.run(recent).check("new_ids_are_new").failing         # 1: today's 3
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
shipped.check(shipped_after).failing         # 1: order 2 shipped before it was made
shipped.check(shipped_after).skipped         # 1: order 3 has not shipped yet
```

- **Missing values** follow the same policy: a row the condition can't
  decide is skipped, and the report names the column that was missing.
- **The description** says the condition in words, "shipped_at ≥
  created_at". Negations, counts of true conditions, struct fields and
  list items have words too: `~c("sku").matches("^X")` reads "sku does not
  match '^X'", `ir.count_true(a, b).eq(1)` "exactly 1 of (…; …) is true",
  and a `list_all` "item.quantity > 0 for every item in order.items". A
  condition without words, such as `ir.is_duplicated(...)`, shows as code.
- **`where=` and `mostly=`** work as for every rule.

### Calendar dates and arithmetic

Calendar validity checks more than a regular expression's shape. An invalid
non-null date is a failure; an actual null is skipped and can be checked with
`NotNull`. The format is `%Y-%m-%d` by default, and `DateFormat` and
`.is_valid_date(format=)` take others made of fixed-width directives: `%Y`
(four digits), `%m`, `%d`, `%H`, `%M` and `%S` (two each), and `%%`, with
letters, spaces and `- / . : , _` between them, such as `"%d/%m/%Y"` or
`"%Y-%m-%dT%H:%M:%S"`. A value has the format's exact shape, each part in its
range and a real day of its month, so `" 2024-01-01"` with a space is not a
date written `YYYY-MM-DD`. Two-digit years and month names are refused: one
guesses a century, the other depends on a language. Every runtime checks the
same way; none parses the format.

```python
dates = qa.sources.InMemory(
    {"evaluated_on": ["2024-02-29", "2025-02-30", None]}
)
valid_date = qa.rules.Satisfies(ir.col("evaluated_on").is_valid_date())
date_result = qa.run(qa.Suite("dates", dataset=dates, checks=[valid_date]))
assert date_result.check(valid_date).failing == 1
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
assert score_result.check(reconciles).failing == 1
```

`+` and `.add()` accept compatible signed integer, floating-point or decimal operands;
mixed numeric families are rejected. Integer addition is checked for signed
64-bit overflow. Decimal128 addition requires matching non-negative scales and
enough precision for an additional carry digit. Floating-point operands widen
to Float64 and follow IEEE arithmetic. Null operands produce null.

`.parse(pa.int64())` reads text as a type, by the rules a file's declared
columns are read with; a value that does not fit fails on its row.

**A row whose sum overflows is invalid** for the checks that compute it: the
check counts it in `invalid`, judges the other rows, and the row counts
against what it requires, as a failing row does. The failure is never
decided from the other side of `&` or `|`. `ir.fails(expression)` is true
where an expression fails on the row.

**Numbers.** Integers and decimals are exact within their supported ranges.
Floats follow IEEE 754 arithmetic, so `0.1 + 0.2` is not `0.3`. Comparisons
use the stored values, with no hidden tolerance; NaN equals NaN and sorts
above other numbers. Only a mean is approximate: its allowed error grows
with the number of values and their average magnitude, as `ir.Mean` defines.
Errors are usually confined to the last few digits, but large positive and
negative values can cancel and lose a small average entirely.

To compare floats that were added or stored with rounding, use `.near()`:

```python
reconciles = qa.rules.Satisfies(
    (ir.col("subtotal") + ir.col("tax")).near(ir.col("total"))
)
kept_to_the_cent = qa.rules.Satisfies(
    (ir.col("subtotal") + ir.col("tax")).near(ir.col("total"), within=0.005)
)
```

- **Up to float rounding:** floats are equal where they differ by no more
  than storing and adding them can cause, which grows with their size:
  `0.1 + 0.2` is near `0.3`, and a cent off on a billion is not.
  `ir.Near` states the allowance step by step, and every runtime computes
  it in that order, so all decide every row alike.
- **`within=`** adds a tolerance of your own, for data that rounds too,
  such as a total kept to the cent: `1.01` is within `0.01` of `1.0`.
- **Integers and decimals are exact:** `.near()` compares them as `.eq()`
  does, and refuses `within=`. `.eq()` on floats compares the stored
  values exactly.

`ir.count_true(predicate1, predicate2, ...)` counts true predicates across the
current row; false and null predicates contribute zero. This is distinct from
`ir.count_where(predicate)`, which aggregates across rows. Use completeness
checks separately when an unknown predicate must not be ignored.

## Results

```python
check = result.check("between:quantity")
check.status          # Status.FAILED
check.check_version   # full definition hash, retained even if the check did not run
check.definition      # immutable CheckDefinition metadata
check.observed        # 0.75: the share of values that passed
check.applies_to      # 4: the rows the check applies to
check.passing         # 3
check.failing         # 1
check.skipped         # 0: rows left out because quantity was missing
check.invalid         # 0: rows on which the check's expressions failed
check.message         # '1 of 4 values are outside [1, 100]; values range from 1 to 250'

result.snapshot       # where the data came from, when, and its fingerprint
result.passed         # False
result.suite_version  # full hash of the check IDs and versions
result.check_definitions  # unique definitions, sorted by full version
result.labels         # {"pipeline": "daily_orders"}: what you gave run(labels=)
result.engine_jobs    # the engine's ID for each piece of work the run sent
```

The snapshot uses common fields across sources:

```python
snapshot = result.snapshot             # None if acquisition could not complete
snapshot.source_kind                  # file, table, dataframe, in_memory, or unknown
snapshot.data_as_of                    # effective data time or acquisition boundary; None if unknown
snapshot.taken_at                      # when acquisition completed
snapshot.fingerprint_kind              # sha256, etag, iceberg_snapshot, delta_version, or None
snapshot.fingerprint                   # full digest or version token, or None
snapshot.fingerprint_covers            # file, table, table_metadata, or None
snapshot.consistency                   # how the read was held
snapshot.engine_version                # server/session version, when reported
```

Reports call these **Data as of**, **Read completed**, **Fingerprint**,
**Consistency**, and **Engine version**, with times to the second; the
record keeps microseconds. **Read completed** is shown only when it falls
in another second than the data time, or the data time is unknown. The
three fingerprint fields are all given, or all null.

| Source | Data time | Consistency | Fingerprint coverage |
| --- | --- | --- | --- |
| File or CKAN file resource | Copy complete, before parsing | `copy` | SHA-256 of the whole file or archive |
| CKAN datastore | Dump copy complete | `row_count_checked` | SHA-256 of the dump file |
| BigQuery | Server time used by every query | `time_travel` | `etag` of table metadata |
| SQL Server | Unknown; completion is recorded | `transaction` | Unavailable |
| Trino Iceberg or Delta Lake | When the table version was pinned | `table_version` | Pinned table snapshot ID or version |
| Other Trino relations | Working copy complete | `working_copy` | Unavailable |
| Spark | Checkpoint materialized | `checkpoint` | Unavailable |
| In memory | Object presented or converted to Arrow | `shared_memory` | Unavailable |

Compare a fingerprint together with its source, kind, coverage and reading
options. A file fingerprint still covers the whole file when `where=` selects
only some rows. An etag identifies metadata, not a checksum of those rows.
The data time does not say when upstream values were originally produced.
Consistency names describe mechanisms: row-count checks miss same-count
replacements; working copies and checkpoints retain the upstream source's
acquisition limits; shared memory requires the caller not to mutate input
during a run. An unknown time or fingerprint stays unknown. Custom source
authors use the enums `qa.SourceKind`, `qa.FingerprintKind`,
`qa.FingerprintCovers`, and `qa.Consistency`; unspecified provenance defaults
to `unknown` or null.

- **Counts:** `applies_to` is the rows a check applies to: those its
  `where=` selects, or every row read. `invalid` is those on which one of
  its expressions, or its `where=`, failed, such as a sum that overflows;
  `invalid_columns` names the columns whose values were invalid, if any.
  A check that judges rows one by one puts every other row in exactly one
  of `passing`, `failing` and `skipped`, so the four add up to
  `applies_to`; a check that decides from an aggregate has only
  `applies_to` and `invalid`, and decides on the valid rows. A check that
  errored or did not run counts nothing.
- **Invalid rows count against a check:** they never pass, so a check that
  requires 100% fails when a row is invalid. Reports say how many, such as
  `1 row invalid: add result does not fit signed Int64`, and
  `failures.invalid(check)` gives them, with the failing rows.
- **Statuses:** `PASSED`; `WARNED` and `FAILED`, the data broke a rule;
  `ERROR`, the check could not decide, for example on a missing column;
  `NOT_RUN`, no check ran because the data could not be read or the checks
  could not be computed.
- **`run()` never raises:** whatever fails, and wherever, the result says
  so. In a pipeline, `result.raise_for_failures()` raises if any check did
  not pass, or the run has an error.
- **Run errors:** `result.error` makes the run `ERROR`, while completed
  checks keep their own results and `status_counts` counts only theirs.
- **Completion timing:** `finished_at` and `duration` include the requested
  failing-row transfer, whether it succeeds or fails.

When a run cannot complete, `result.error` says where it stopped, what went
wrong, and why, in fields a program can act on:

```python
result.error.step        # Step.READ: where the run stopped
result.error.type        # ErrorType.NOT_FOUND: what went wrong
result.error.raised_by   # 'File': the part that reported it
result.error.cause       # 'FileNotFoundError': the original error's class
result.error.engine_code # the service's own code, such as CKAN's 'Not Found Error'
result.error.details     # facts, such as {'http_status': 404}
result.error.message     # what failed, why, what helps, and what was kept
result.warnings          # columns with invalid values, then later problems, such as a failed clean-up
```

- **Steps:** `read` and `compute` mean no check ran. `load_failing_rows`
  and `clean_up` mean the checks were decided, and keep their results.
- **Types:** `invalid_data`, `invalid_definition`, `not_found`,
  `permission_denied`, `limit_exceeded`, `timed_out`, `unavailable`,
  `not_supported`, or `unknown`. `invalid_definition` means the suite or
  its source cannot work as defined, such as `member=` for a file that is
  not a ZIP archive. An `unknown` error still names its cause exactly.
- **HTTP:** a download or a CKAN request that fails is typed by its status,
  which `details` records: 401, 403 and 407 are `permission_denied`; 404
  and 410 `not_found`; 408 and 504 `timed_out`; 429 `limit_exceeded`; 500,
  502 and 503 `unavailable`.
- **Engines:** an engine's own code is the `engine_code`, and decides the
  type where its meaning is clear: BigQuery's reason
  (`bytesBilledLimitExceeded` is `limit_exceeded`), Trino's error name
  (`EXCEEDED_TIME_LIMIT` is `timed_out`), Spark's condition
  (`FAILED_READ_FILE.FILE_NOT_EXIST` is `not_found`), and SQL Server's
  SQLSTATE (`28000`, a refused login, is `permission_denied`). `details`
  holds BigQuery's `job_id` and `location`, Trino's `query_id`, and Spark's
  `sqlstate`. A query an engine rejects is the error of the checks it
  computes, with the same code, type and `details`.
- **What helps:** the message says the specific fix when the part that
  raised the error knows one, such as "Select one with member=."; otherwise
  the general advice for its type.
- **What goes in the record:** Quollara's own words, and only the class of
  any other error, whose message can quote the data. The full error, with
  its traceback, is logged at `WARNING` by the `quollara` logger, so it shows
  on stderr unless your logging configuration says otherwise.
- **One error per run:** a later failure, such as cleaning up after the
  failing rows could not be loaded, is one of `result.warnings`.
- **Columns with invalid values:** each is a warning at step `read`, of
  type `invalid_data`, with `details` `{"column": "quantity", "invalid": 2,
  "values": 5, "expected": "a valid int64"}`, in the data's column order
  and before any later failure. A warning never changes the run's status.
  SQL Server text that is not valid Unicode is an invalid value too.

A check that cannot decide is `ERROR`, and its own `error` has the same
fields. The other checks are not affected:

```python
error = result.check("not_null:customer").error
error.step               # Step.COMPUTE: its values could not be computed
error.type               # ErrorType.NOT_FOUND
error.raised_by          # 'PolarsRuntime'
error.message            # "Could not compute the check: column 'customer' not found. ..."
```

- **Where a check stops:** at `compute`, when its definition does not fit
  the data, such as a missing column or a type that does not fit, or the
  runtime or engine cannot compute it; or at `decide`, when its rule's own
  code fails: `evaluate` raises, returns no `Outcome`, or counts more rows
  than the check applies to. There `raised_by` is the rule's class. Only a
  check stops at `decide`.
- **A rule's own error:** its class only, as in "Positive.evaluate raised
  ValueError", since its message can quote the data; the log has the rest,
  with the check's ID. A rule that raises a `QuollaraError` gives its own
  words, type and `helps`.
- **One error per check:** the first of its problems, as a run has one.

## Reports

```python
qa.report.show(result)              # the terminal, a log, or the HTML report in a notebook
text = qa.report.to_text(result)    # the same, as plain text for a logger
data = qa.report.to_json(result)    # a versioned JSON document
page = qa.report.to_html(result)    # one self-contained HTML page
```

- **Read top to bottom:** the suite and its status, then labeled sections:
  Summary, Data, Checks, and Run. Each problem is shown once, in the section
  it concerns: a check's error under Checks, and the run's error under Data
  if it stopped while reading, otherwise under Run, with its type, the part
  that raised it, and the original error's class.
- **Observed and Required:** a share is shown as a percentage, and what a
  check required as a range, such as `≥ 98%`, `10 to 20`, or `100%`.
- **Skipped rows:** a check that left rows out because a value was missing
  says so under its description, such as `177 rows skipped: status is
  missing`, whether it passed or not.
- **In a notebook,** a result alone in a cell shows the HTML report.
- **The JSON document** is the record to keep or send on. Each observed
  value, and each end of a required range, is exact text with its type,
  such as `"float"`, `"date"`, or `"decimal"`. Counts remain integers.
- **The HTML page** loads nothing and runs no JavaScript, so you can attach or
  archive it.
- **Links:** the snapshot's source is a link in terminals and HTML.

### Save a run, reopen its report, and analyze it

Each run gives one JSON document, also when it could not read its data:

- `schema_version`: the version of the document's format, `1`.
- `run`: the run's ID, suite, status, times, rows read, the part of the
  data it checked, where the data came from, and the run's error. The part
  checked is `where`, in words, and `slice`, the same as values: each
  column's exact text, such as `{"day": "2026-10-27"}`, with its type in
  `slice_types`, `{"day": "date"}`. Its `labels` are those you gave
  `run()`, `{}` if none.
- `checks`: one row per check, with its counts, what it observed and
  required, and its error.
- `warnings`: one row per warning.
- `engine_jobs`: one row per piece of work the engine ran for the run, in
  the order sent: its `step` and the engine's `job_id`.
- `definitions`: each check's definition, once.

Each check, warning and engine job carries the run's `run_id` and its
`position`, so
it keeps its run and its order when the document is split into tables. A
value that is not known is `null`; it never becomes zero.

```python
import json
from pathlib import Path

# Save the document wherever your application keeps run history.
Path("run.json").write_text(qa.report.to_json(result), encoding="utf-8")

# Later, without the dataset or the suite:
saved = json.loads(Path("run.json").read_text(encoding="utf-8"))
qa.records.validate(saved)
qa.report.show(saved)
Path("report.html").write_text(qa.report.to_html(saved), encoding="utf-8")

# Many saved documents become five tables.
tables = qa.records.to_tables([saved])
runs = tables["runs"]
checks = tables["check_results"]
warnings = tables["warnings"]
jobs = tables["engine_jobs"]
definitions = tables["check_definitions"]
```

- **Reports read saved documents:** every report takes a run's result or a
  saved document, and shows the same report. A document is checked first;
  `ValueError` names the field that is wrong, never its value. Nothing is
  read from the source again.
- **Tables:** `qa.records.to_tables()` gives Arrow tables with the same
  columns every time, even when empty, so they survive Parquet. Counts are
  integers; an observed or required value is exact text with its type,
  such as `"0.25"` and `"float"`; times are in UTC; an error's `details`
  and a definition are JSON text. So are `slice` and `slice_types`, with
  their keys sorted, so the runs of one day share one value of `slice` to
  group by, and `json_extract(slice, '$.day')` reads the day; and so are
  `labels`, so `json_extract(labels, '$.pipeline')` reads a label.
- **The same run twice** in one call is kept once; two different documents
  with one run ID raise `ValueError`. Storing the tables, and keeping each
  run once across calls, is up to your application.
- **The format:** `qa.records.schema()` returns the JSON Schema every
  document follows.

### Compare runs under the same rule

A check's ID names the question; its `check_version` says exactly how it
was asked. The version is the SHA-256 of the check's definition, which the
document keeps under `definitions`. For `Between("quantity", 1, 100)`:

```json
{
  "check_version": "5edb752ff5cad290c857ed3cee517c9980a6fc58a4df681131f175e920406059",
  "rule_type": "between",
  "revision": 1,
  "definition": {
    "fields": {"column": "quantity", "low": 1, "high": 100},
    "computes": {
      "failing": {"node": "count_where", "predicate": {"node": "not", "operand": {…}}},
      "rows": {"node": "row_count"},
      …
    },
    "failing_rows": {
      "node": "not",
      "operand": {
        "node": "between",
        "operand": {"node": "col", "name": "quantity"},
        "low": {"node": "lit", "value": 1},
        "high": {"node": "lit", "value": 100}
      }
    },
    "ir_revision": 1
  }
}
```

- **What changes the version:** the rule's fields, such as a bound,
  `mostly=`, `severity=` or its own `where=`; what it computes; and its
  revision. Changing the bound from 100 to 200 gives a new version.
- **What keeps it:** the check's `name=` and `description=`, the order of
  `InSet`'s values, the suite's name and `where=`, and the Quollara version.
- **Values keep their type:** `100`, `100.0` and `Decimal("100")` give
  different versions. A float is written `{"float": "0.95"}`, a decimal
  `{"decimal": "1.10"}`, and a date `{"date": "2025-05-08"}`, since plain
  JSON would not keep them exactly.
- **The suite's version** is the SHA-256 of its check IDs and versions.
  Reports show its first 12 characters under Summary; group and join on
  all 64.

A pass because a rule was relaxed then stays apart from a pass because the
data was repaired:

```sql
SELECT c.check_id, c.check_version,
       json_extract(d.definition, '$.fields.high') AS high,
       COUNT(*) AS runs,
       SUM(CASE WHEN c.status = 'passed' THEN 1 ELSE 0 END) AS passed
FROM check_results AS c
JOIN check_definitions AS d ON c.check_version = d.check_version
GROUP BY c.check_id, c.check_version, high;
```

## Failing rows

Rows stay outside results and reports. To see them in memory, request a view:

```python
failures = qa.FailingRows(limit=100)
result = qa.run(suite, failing_rows=failures)

failures.all()                          # every failing row once, with the checks it failed
failures.for_check("between:quantity")  # one check's failing rows
failures.run_id                         # the run whose rows are held
```

- **Explicit capture:** without a view, a run captures no rows.
- **Per-check limit:** `limit=100` keeps at most 100 failing rows per check,
  selected inside the engine. `None` keeps them all; zero keeps none.
  Counts in the result still describe every row the check applies to.
- **Passing checks:** captured rows include the failures a check tolerated.
- **Original values:** each check's rows keep the source columns and types.
  `all()` adds `failed_checks`, with leading underscores if that name is
  already taken. A source row shared by checks appears once; identical
  source rows remain separate.
- **Failed transfer:** the run becomes `ERROR`, with `result.error` at
  step `load_failing_rows` and in the report's Run section. Completed checks
  keep their outcomes. Earlier rows and their `run_id` stay in the view, as they do
  when a run could not read or compute its data.
- **Read after a run:** before the first successful load, `all()` and
  `for_check()` raise `LookupError`. `check_ids` lists captured checks in
  suite order, including checks with no failing rows. Asking for a check
  whose rows were not captured raises `KeyError`.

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

### Link a run to your pipeline and to the engine's work

Give a run labels, to say which pipeline run, job or commit it ran for:

```python
result = qa.run(suite, labels={"pipeline": "daily_orders", "commit": "a1b2c3d"})
result.labels   # {"commit": "a1b2c3d", "pipeline": "daily_orders"}
```

- **Labels** are text, by name; Quollara gives no name a meaning. A name
  that is empty, or a name or value that is not text, raises when `run()`
  is called, before anything is read, naming the label but never its
  value. The record keeps them, and reports show each as `Label pipeline`
  under Run ID. They go wherever the record goes, so keep secrets and
  personal data out of them.
- **The engine's work:** `result.engine_jobs` lists each piece of work the
  engine ran for the run, as a `qa.EngineJob`, in the order sent, with the
  step it was for: `read`, `compute`, `load_failing_rows` or `clean_up`;
  work sent by a read that failed is kept. To find the run of a job, query the `engine_jobs`
  table by `job_id`. Reports leave them out; the record has them.

| Runtime | `job_id` | The run's ID on the engine's side |
|---|---|---|
| BigQuery | Each query job's ID | Each job's label `quollara_run_id`, beside `application: quollara`, so `INFORMATION_SCHEMA.JOBS` finds a run's jobs and their cost |
| Trino | Each query's ID | None: the connection is yours, so set `client_tags` on it |
| Spark | Each job's ID in the application named in `source_details` | The job tag `quollara-run-<run_id>`, added beside your own tags and job group while the run works |
| SQL Server | None: the driver gives no query ID | None |
| Polars | None: it runs in the process | None |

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
    revision: ClassVar[int] = 1
    column: str

    def metrics(self) -> Mapping[str, ir.Agg]:
        column = ir.col(self.column)
        return {
            "not_positive": ir.count_where(column.le(0)),
            "missing": ir.count_where(column.is_null()),
        }

    def failing_rows(self) -> ir.Expr:
        return ir.col(self.column).le(0)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        bad, missing = values["not_positive"], values["missing"]
        return Outcome.within(
            bad, maximum=0, unit=Unit.COUNT, failing=bad, skipped=missing,
            missing_columns=[self.column] if missing else [],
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
- **Counted rows:** a rule that judges rows one by one gives `failing=` and
  `skipped=` together on its outcome, with `missing_columns=` for the
  skipped rows, so a run can count the rows that passed. A rule that gives
  neither decides from an aggregate. Reports show skipped rows as the
  built-in rules' are.
- **Invalid rows:** a rule's metrics never read a row on which one of its
  expressions fails; the run counts those rows itself. To judge them, as
  the built-in rules do, add `"invalid": ir.count_invalid()` to the
  metrics, and count them in the share's denominator.

### Version custom rules

Each rule class declares its own `revision`, a whole number from 1, as
`Positive` above does: `revision: ClassVar[int] = 1`.

- **Raise the revision** when what the rule decides changes in a way its
  fields and expressions do not show: its `evaluate()`, or a field's
  default. A new field value or expression changes the version by itself;
  rewording or refactoring that keeps the meaning needs nothing.
- **A subclass declares its own revision,** even a subclass of a built-in
  rule.
- **Fields hold plain values:** bool, int, float, Decimal, str, dates and
  times, enums, Arrow types, and lists, tuples, sets and dicts of them; or
  IR. A suite refuses anything else when it is created, before reading
  data, and says which check and field:
  `checks[0] (not_null:quantity): mostly is of type numpy.float64, which a
  check's definition cannot record.` Convert such a value first, as with
  `float(x)`.
- **Keep a check as it was.** A suite records each check's definition when
  it is created. If a check changes afterwards, such as a list it holds,
  the run stops before reading, with an `invalid_definition` error that
  names the check and says to create the suite again.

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
  It is invalid, with why, where one of the check's expressions, or its
  `where=`, fails on it. Otherwise it fails, is skipped because a value
  the check needs is missing, or passes. A custom rule that only evaluates aggregate metrics
  gives no row verdicts; the last line says what it decided.
- **In tests:** `tried.failing`, `tried.skipped` and `tried.invalid` are row positions,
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
