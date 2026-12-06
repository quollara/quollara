# Results

<!-- live -->

`RunResult` holds the evidence from one execution of a suite. Read it after the
runtime finishes, including when an operation fails. Use the run outcome to
decide whether a task can continue. Use individual check and delivery outcomes
to identify who can act.

## Check outcomes

Run the order checks and look up a requirement by its ID.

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

For a built-in passing share, divide passing by passing + failing + invalid.
Excluded and skipped rows contribute nothing to that denominator. With no
denominator a built-in row check can pass without an observed or required
value. For decided row checks, passing, failing, skipped and invalid add up to
`applies_to`. Invalid expressions in a check's selection count toward it.
Custom rules can report counts or other units and decide how invalid rows
affect their outcome.

## Run outcome

Inspect the run separately from the counts of check outcomes.

```python
print(result.status.value, result.passed)
print({
    status.value: count
    for status, count in result.status_counts.items()
    if count
})
```

```text
failed False
{'failed': 3}
```

```python
warned = qa.run(
    qa.Suite(
        "orders",
        dataset=orders,
        checks=[qa.rules.NotNull("order_id", severity=qa.Severity.WARN)],
    ),
    runtime=PolarsRuntime(),
)
print(warned.status, warned.passed)
```

```text
warned True
```

A failed delivery makes the run FAILED and stops row checks. A violation at
warning severity yields WARNED. Operational errors give ERROR. `status_counts`
counts checks only. `raise_for_failures()` escalates a result whose `passed` is
false.

## Run and check errors

Inspect the operation, error type and component when a run stops.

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

```python
delivery = qa.run(
    qa.Suite(
        "orders",
        dataset=missing,
        checks=[qa.rules.NotNull("id")],
        delivery=qa.Delivery(availability=qa.delivery.File()),
    ),
    runtime=PolarsRuntime(),
)
print(delivery.status, delivery.checks[0].stopped_by, delivery.source.read)
```

```text
failed availability False
```

```python
no_customer = qa.sources.InMemory({"order_id": [1, 2]}, name="orders")
customers = qa.run(
    qa.Suite(
        "orders",
        dataset=no_customer,
        checks=[qa.rules.NotNull("order_id"), qa.rules.NotNull("customer")],
    ),
    runtime=PolarsRuntime(),
)
error = customers.check("not_null:customer").error
print(error.step.value, error.type.value, error.raised_by)
print(customers.check("not_null:order_id").status.value)
```

```text
compute not_found PolarsRuntime
passed
```

A check error can leave other checks decided. A rule can fail at compute or
decide. A failure during row transfer or clean-up preserves completed check
outcomes. Inspect `result.error` for run errors and `check.error` for check
errors. Fields include step, type, raised_by, cause, message and available
engine details. Error types distinguish invalid data or definitions, missing
input, permissions, limits, timeouts, unavailable operations, unsupported
operations and unknown errors. The quollara logger has the underlying
traceback. Run warnings can flag unrecognized marker columns, invalid input
values after computation or a later clean-up problem. They do not change the
run outcome.

## What the run read

Check the source kind, observed columns and fingerprint coverage.

```python
source = result.source
print(source.kind.value, source.consistency.value)
print(source.fingerprint_kind, source.fingerprint)
print([
    (c.column_name, c.ordinal_position, c.data_type) for c in source.columns
])
```

```text
in_memory shared_memory
None None
[('order_id', 1, 'int64'), ('quantity', 2, 'int64'), ('status', 3, 'string')]
```

```python
trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
trips_suite = qa.Suite(
    "green_taxi_trips",
    dataset=trips,
    checks=[qa.rules.NotNull("VendorID")],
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

A file lookup can leave `source.read=False`, a location and metadata-only
files. Observed columns and file digests require a completed read. If the run
has no source evidence, `source` can be None. A file digest identifies bytes. A
folder digest also covers relative paths. A table metadata etag identifies
metadata. Consult the [source page](sources/README.md) for the consistency
mechanism and its guarantee. The record distinguishes data time, read
completion and a source-reported write time. For a folder, interpret the data
time and read completion as observations at the end of acquisition.

## Failing rows

Request a bounded view when a data owner needs individual records.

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

Use `for_check(check)` for failing rows and `invalid(check)` for expression or
conversion failures. A passing check can have failing rows within its
threshold. The limit applies per check. Zero captures no rows and None requests
all. `all()` includes each captured failing row once with its check IDs.
Identical input rows remain distinct.

Declared CSV columns can retain their raw text in capture. Engine transfers may
omit unsupported columns or substitute missing values for unrepresentable
fields. Inspect `left_out` for column details. Before a successful load the
view raises LookupError. If transfer fails it retains its last successful run
ID and rows. Use [Reports](reports.md) to present outcomes and [Run
records](records.md) to save evidence.
