# Results

<!-- live -->

`qa.run()` returns a result that holds every check's outcome, what the run
read, and any error, in fields a program can act on. Nothing that goes wrong
with the data, its source or the engine raises: whatever fails, and wherever,
the result says so. Only arguments that cannot make a run raise, when `run()`
is called and before anything is read, such as a label that is not text (see
[pipelines](pipelines.md)).

The examples on this page use the quick start's checks:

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
```

## A check's result

```python
check = result.check("between:quantity")
print(check.status.value)
print(check.observed, check.applies_to, check.passing, check.failing)
print(check.skipped, check.invalid)
print(check.message)
```

```text
failed
0.75 4 3 1
0 0
1 of 4 values is outside [1, 100]; values range from 1 to 250
```

`observed` is the share of judged rows that passed. `applies_to` counts the
rows the check applies to: those its `where=` selects, or every row read.
`invalid` counts the rows on which one of its expressions, or its `where=`,
failed, such as a sum that overflows, and `invalid_columns` names the columns
whose values were invalid. A check that judges rows one by one puts every
other row in exactly one of `passing`, `failing` and `skipped`, so the four
counts add up to `applies_to`. A check that decides from an aggregate has
only `applies_to` and `invalid`, and decides on the valid rows. A check that
errored or did not run counts nothing.

Invalid rows count against a check. They never pass, so a check that requires
100% fails when a row is invalid. Reports say how many and why, such as
`1 row invalid: amount is invalid`, and the failing-row view gives them.
The record keeps no cause for a row where arithmetic failed, so the report
names every cause arithmetic can have: a result that does not fit, a zero
divisor, or an integer too large to convert to a float exactly.

Each check also keeps `check_version`, the full hash of its definition, even
when it did not run, and `definition`, the definition itself, which
[reports and records](records.md#compare-runs-under-the-same-rule) explains.

## Statuses

A check is `PASSED` when the data keeps its rule. It is `FAILED` when the data
breaks it, or `WARNED` when it breaks a check whose severity is a warning. It
is `ERROR` when it could not decide, for example because its column is
missing. Every check is `NOT_RUN` when the data could not be read, the checks
could not be computed, or the suite's delivery was not as expected. A check
that did not run says what stopped it in `stopped_by`: the delivery step that
failed, such as `"availability"`, or `"run"` when the run stopped before its
checks.

The run's own status follows from its checks and its error. `result.passed`
is true only when no check failed or errored and the run has no error. In a
pipeline, `result.raise_for_failures()` raises when it is false.

```python
print(result.status.value, result.passed)
print({status.value: count for status, count in result.status_counts.items() if count})
```

```text
failed False
{'failed': 3}
```

## Run errors

When a run cannot complete, `result.error` says where it stopped, what went
wrong, and why. Here the file is missing:

```python
missing = qa.sources.File("missing.csv")
failed = qa.run(
    qa.Suite("orders", dataset=missing, checks=[qa.rules.NotNull("order_id")]),
    runtime=PolarsRuntime(),
)
error = failed.error
print(error.step.value, error.type.value, error.raised_by, error.cause)
print(failed.checks[0].status.value)
```

```text
read not_found File FileNotFoundError
not_run
```

The step says where the run stopped. At `read` or `compute`, no check ran. At
`load_failing_rows` or `clean_up`, the checks were decided and keep their
results, while the run is `ERROR` and `status_counts` counts only the checks.
A run has one error; a later failure, such as cleaning up after the failing
rows could not be loaded, becomes one of `result.warnings`.

The type says what went wrong: `invalid_data`, `invalid_definition`,
`not_found`, `permission_denied`, `limit_exceeded`, `timed_out`,
`unavailable`, `not_supported` or `unknown`. `invalid_definition` means the
suite or its source cannot work as defined, such as `member=` for a file that
is not a ZIP archive. An `unknown` error still names its cause exactly.

`raised_by` names the part that reported the error, and `cause` the class of
the original error. `engine_code` is the service's own code, and `details`
holds facts such as `{"http_status": 404}`. The message says what failed, why,
what helps, and what was kept. When the part that raised the error knows a
specific fix, such as "Select one with member=.", the message gives it;
otherwise it gives the general advice for its type.

A failed download or CKAN request is typed by its HTTP status, which
`details` records. 401, 403 and 407 are `permission_denied`; 404 and 410
`not_found`; 408 and 504 `timed_out`; 429 `limit_exceeded`; and 500, 502 and
503 `unavailable`.

An engine's own code decides the type where its meaning is clear: BigQuery's
reason, as `bytesBilledLimitExceeded` is `limit_exceeded`; Trino's error
name, as `EXCEEDED_TIME_LIMIT` is `timed_out`; Spark's condition, as
`FAILED_READ_FILE.FILE_NOT_EXIST` is `not_found`; and SQL Server's SQLSTATE,
as `28000`, a refused login, is `permission_denied`. `details` holds
BigQuery's `job_id` and `location`, Trino's `query_id`, and Spark's
`sqlstate`. A query an engine rejects is the error of the checks it computes,
with the same code, type and details.

The record holds Quollara's own words, and only the class of any other error,
whose message could quote the data. The full error, with its traceback, is
logged at `WARNING` by the `quollara` logger, so it shows on standard error
unless your logging configuration says otherwise.

## Check errors

A check that cannot decide is `ERROR`, and its own `error` has the same
fields. The other checks are not affected.

```python
no_customer = qa.sources.InMemory({"order_id": [1, 2]}, name="orders")
customers = qa.run(qa.Suite(
    "orders",
    dataset=no_customer,
    checks=[qa.rules.NotNull("order_id"), qa.rules.NotNull("customer")],
), runtime=PolarsRuntime())
error = customers.check("not_null:customer").error
print(error.step.value, error.type.value, error.raised_by)
print(customers.check("not_null:order_id").status.value)
```

```text
compute not_found PolarsRuntime
passed
```

A check stops at `compute` when its definition does not fit the data, such as
a missing column or a type that does not fit, or when the runtime or engine
cannot compute it. It stops at `decide` when its rule's own code fails, which
only a [custom rule](custom-rules.md) can do: its `evaluate()` raises, returns
no outcome, or counts more rows than the check applies to. There `raised_by`
is the rule's class, and the message gives only the class of what was raised,
as in "Positive.evaluate raised ValueError", since its message could quote
the data; the log has the rest, with the check's ID. A rule that raises a
`QuollaraError` gives its own words, type and advice. A check has one error,
the first of its problems.

## Warnings

`result.warnings` lists the columns with invalid values, then any later
problem, such as a failed clean-up. A column with invalid values is a warning
at step `read`, of type `invalid_data`, with details such as
`{"column": "quantity", "invalid": 2, "values": 5, "expected": "a valid int64"}`,
in the data's column order. A warning never changes the run's status. Text in
SQL Server that is not valid Unicode is an invalid value too.

## What the run read

`result.source` records where the data came from and how it was read, with
the same fields for every source, and the columns it read, as the checks saw
them. It is `None` when the run could not read its data.

```python
source = result.source
print(source.kind.value, source.consistency.value)
print(source.fingerprint_kind, source.fingerprint)
print([(c.column_name, c.ordinal_position, c.data_type) for c in source.columns])
```

```text
in_memory shared_memory
None None
[('order_id', 1, 'int64'), ('quantity', 2, 'int64'), ('status', 3, 'string')]
```

A file source also lists its files in `source.files`, each with its
location, size, modified time and the SHA-256 of its bytes, so the same
content can be recognized wherever and whenever it arrives. A folder lists
each file it read. Here is what a run records about the green taxi trips of
January 2024, which New York City's Taxi and Limousine Commission publishes
as a Parquet file, the data of [your first real run](getting-started.md):

```python
trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
trips_suite = qa.Suite(
    "green_taxi_trips", dataset=trips, checks=[qa.rules.NotNull("VendorID")]
)
read = qa.run(trips_suite, runtime=PolarsRuntime()).source
print(read.kind.value, read.consistency.value, read.fingerprint_kind)
for file in read.files:
    print(file.location)
    print(file.size, file.modified_at, file.sha256)
```

```text
file copy sha256
https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet
1362284 2024-03-21 15:35:45+00:00 1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad
```

The run read a copy of the file, so every check saw the same bytes, and the
fingerprint is the SHA-256 of that copy. The modified time is the server's
`Last-Modified`. For a suite with a `delivery=`, a delivery that was found
but could not be read keeps its source too: where the run looked, and the
files it found, without digests, since their bytes were not read. Then
`source.read` is false, and `taken_at` is `None`.

`data_as_of` is when the data is as of: the time the source gives for its
data, or else when the read completed, and `None` if unknown. `taken_at` is
when the read completed. `fingerprint_kind`, `fingerprint` and
`fingerprint_covers` say what identifies the data read, such as the SHA-256 of
a file; the three are all given, or all missing. `consistency` names how the
read was held consistent, and `engine_version` the engine's version, when it
reports one. Reports call these Data as of, Read completed, Fingerprint,
Consistency and Engine version, with times to the second, while the record
keeps microseconds. Read completed is shown only when it falls in another
second than the data time, or the data time is unknown.

| Source | Data as of | Consistency | Fingerprint |
| --- | --- | --- | --- |
| File, or CKAN file resource | the copy completed, before parsing | `copy` | SHA-256 of the whole file or archive |
| CKAN datastore | the download completed | `row_count_checked` | SHA-256 of the download |
| BigQuery | the server time every query used | `time_travel` | `etag` of the table's metadata |
| Snowflake | the moment every query read, by Time Travel | `time_travel` | none |
| SQL Server, PostgreSQL, MySQL | unknown; when the read completed is recorded | `transaction` | none |
| Trino, Iceberg or Delta Lake | when the table version was pinned | `table_version` | the pinned snapshot ID or version |
| Trino, other relations | the working copy completed | `working_copy` | none |
| Spark | the checkpoint completed | `checkpoint` | optional `spark_rows_v1` digest of the selected rows |
| In memory | the object was presented or converted to Arrow | `shared_memory` | none |

Compare file and table fingerprints together with their source, kind, coverage
and reading options. A file's fingerprint covers the whole file even when `where=` selects
only some rows, and an etag identifies metadata, not the rows. The data time
does not say when upstream values were produced. Each consistency names a
mechanism with its limits: a row-count check misses a replacement with the
same number of rows, working copies and checkpoints keep the limits of the
source they copy, and shared memory requires that nothing changes the input
during a run. A time or fingerprint that is not known stays unknown.

Spark row fingerprints have coverage `rows_read`. Two `spark_rows_v1`
digests with that coverage can be compared across Spark application IDs.
A match is evidence of the same named, typed rows with the same duplicate
counts. A missing fingerprint or a different kind or coverage leaves the
comparison unknown. The source URI still identifies the application and the
DataFrame name. See [Spark DataFrames](sources/spark.md#comparing-reruns).

The result also keeps `suite_version`, the hash of its check IDs and
versions, `check_definitions`, each definition once, `labels`, and
`engine_jobs`, which [pipelines](pipelines.md) explains. `finished_at` and
`duration` include the transfer of failing rows, whether it succeeds or
fails.

## Failing rows

Rows stay out of results and reports. To see them in memory, pass the run a
view:

```python
failures = qa.FailingRows(limit=100)
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
print(failures.for_check("between:quantity").to_pylist())
print(failures.check_ids)
```

```text
[{'order_id': 3, 'quantity': 250, 'status': 'lost'}]
('not_null:order_id', 'between:quantity', 'in_set:status')
```

Without a view, a run captures no rows. `limit=100` keeps at most 100 failing
rows per check, selected inside the engine; `None` keeps them all, and zero
none. The counts in the result still describe every row the check applies to.
A check that passed within its tolerance still has its failing rows captured.

Each check's rows keep the source's columns and types. `all()` gives every
failing row once and adds a `failed_checks` column, with leading underscores
if that name is taken; identical source rows stay separate. A column of a
type Quollara
[cannot read exactly](sources/README.md#columns-quollara-cannot-read) cannot
be sent, so the rows leave it out, and `left_out` names each such column,
with why. `invalid(check)`
gives the rows a check counted as invalid. `run_id` is the run whose rows the
view holds, and `check_ids` lists the captured checks in suite order,
including checks with no failing rows.

Before the first successful load, `all()` and `for_check()` raise
`LookupError`, and asking for a check whose rows were not captured raises
`KeyError`. If the transfer fails, the run becomes `ERROR`, with
`result.error` at step `load_failing_rows`, while the checks keep their
outcomes. The view keeps its earlier rows and `run_id`, as it does when a run
could not read or compute its data.
