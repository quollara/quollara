# CKAN

<!-- service: ckan -->

`qa.sources.Ckan` checks the resources of a CKAN open-data portal: a table in
the portal's datastore, or a file such as a CSV or Parquet upload. A run
downloads the resource, checks it with `PolarsRuntime`, and records the
SHA-256 of what it downloaded, so the record shows exactly which data the
run checked.

`Ckan` is part of Quollara, and needs no extra. It reads public resources: it
sends no API key, and uses only CKAN's standard API.

## Find the resources of a dataset

A CKAN dataset holds one or more resources, each with its own ID. List them
with `resources()`, which asks the portal.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

portal = qa.sources.Ckan("http://127.0.0.1:8899")
for resource in portal.resources("daily-orders"):
    print(resource.name)
    print(f"  ID:      {resource.id}")
    print(f"  Format:  {resource.format}")
    print(f"  Kind:    {resource.kind}")
```

```text
Orders
  ID:      6b1f6e2c-3d4a-4f5e-9a7b-2c8d1e0f4a51
  Format:  CSV
  Kind:    table
Orders of 12 November 2026
  ID:      9d3c2b1a-8e7f-4a6b-b5c4-d3e2f1a0b9c8
  Format:  CSV
  Kind:    file
```

The name of a dataset is the last part of the URL of its page on the portal.
The ID of a resource is in the URL of the resource's page.

## Check a datastore table

1. Select the resource by its ID with `resource()`. This does not contact the
   portal.
2. Run the suite. The run reads the table with the column types the portal
   declares.

```python
orders = portal.resource("6b1f6e2c-3d4a-4f5e-9a7b-2c8d1e0f4a51", name="orders")
suite = qa.Suite(
    "orders",
    dataset=orders,
    checks=[
        qa.rules.NotNull("amount"),
        qa.rules.Between("amount", 0, None),
    ],
)
result = qa.run(suite, runtime=PolarsRuntime())
print(f"Run status:  {result.status.value}")
for check in result.checks:
    print(check.check_id)
    print(f"  Status:   {check.status.value}")
    print(f"  Message:  {check.message}")
```

```text
Run status:  failed
not_null:amount
  Status:   failed
  Message:  1 of 4 rows is missing amount
between:amount
  Status:   failed
  Message:  1 of 3 values is below 0; values range from -5.0 to 40.0
```

The datastore's `numeric` columns read as floats, and a value that a float
cannot hold exactly is invalid. To check a column as an exact decimal,
declare its type: `schema={"amount": pa.decimal128(10, 2)}` replaces the
portal's type. The run leaves out the `_id` column that CKAN adds to
each table.

## Check a file

A file resource is read by its format: the portal's format, or the extension
of its file name. The columns of a CSV file are text, unless you declare
their types with `schema=`.

```python
import pyarrow as pa

daily = portal.resource(
    "9d3c2b1a-8e7f-4a6b-b5c4-d3e2f1a0b9c8",
    name="orders_20261112",
    schema={"amount": pa.decimal128(10, 2)},
)
suite = qa.Suite(
    "orders",
    dataset=daily,
    checks=[qa.rules.Between("amount", 0, None)],
)
result = qa.run(suite, runtime=PolarsRuntime())
check = result.checks[0]
print(f"Run status:  {result.status.value}")
print(f"Message:     {check.message}")
```

```text
Run status:  failed
Message:     1 of 2 values is below 0; values range from -5.00 to 25.00
```

`resource()` also takes the settings of [File formats](formats.md), such as
`delimiter=`, `encoding=`, `member=` for a ZIP archive, or a format reader in
`format=`.

## When the portal has no such resource

If the portal does not find the resource, `qa.run` does not raise an
exception. The run stops before the checks and records the reason.

```python
gone = portal.resource("00000000-0000-0000-0000-000000000000", name="orders")
refused = qa.run(
    qa.Suite("orders", dataset=gone, checks=[qa.rules.NotNull("amount")]),
    runtime=PolarsRuntime(),
)
print(f"Run status:    {refused.status.value}")
print(f"Error:         {refused.error.type.value}")
print(f"Message:       {refused.error.message}")
print(f"Check status:  {refused.checks[0].status.value}")
```

```text
Run status:    error
Error:         not_found
Message:       Could not read dataset 'orders': http://127.0.0.1:8899/api/3/action/resource_show: HTTP 404 while requesting resource '00000000-0000-0000-0000-000000000000': Not found: Resource was not found. Check the requested ID and API endpoint. No check ran.
Check status:  not_run
```

`resources()` asks the portal when you call it, so a dataset that the portal
does not find raises a `SourceError` there.

## What the record keeps

The result says where the run downloaded the data, how it held the read, and
the SHA-256 of the download.

```python
read = result.source
print(f"Location:  {read.files[0].location}")
print(f"Held as:   {read.consistency.value}")
print(f"Size:      {read.files[0].size} bytes")
print(f"SHA-256:   {read.fingerprint}")
```

```text
Location:  http://127.0.0.1:8899/dataset/daily-orders/resource/9d3c2b1a-8e7f-4a6b-b5c4-d3e2f1a0b9c8/download/orders_20261112.csv
Held as:   copy
Size:      111 bytes
SHA-256:   bf909cf7839c5eb605809fe1daf7f04773a43dfa65aaab710bf9048c16850d7d
```

A file is downloaded once, and the run checks that copy: it is held as
`copy`. A datastore table is downloaded as CKAN's CSV dump. The run counts
the table's rows before and after the download, and compares both counts
with the rows it read: it is held as `row_count_checked`. A change during the
download that keeps the same number of rows cannot be seen. A datastore
table read with a CSV reader in `format=` keeps its `_id` column.

The built-in delivery adapters take files, folders and tables, not CKAN
resources: check a resource with row checks. See [How a run holds its
read](../runtimes/held-read.md).
