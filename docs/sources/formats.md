# File formats

A format reader turns a local payload into a table. `File`, `Folder` and CKAN
acquire the bytes before parsing. A delivery compares the resulting columns
with its expected schema. Choose the reader's types to preserve identifiers and
expose invalid amounts.

## CSV text

Keep an identifier as text to preserve leading zeros.

```python
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

path = Path("orders.csv")
path.write_text("id,quantity\n001,5\n002,NA\n003,ten\n", encoding="utf-8")
ids = qa.sources.File(path).snapshot().table.column("id").to_pylist()
print(f"Values of id:  {ids}")
```

```text
Values of id:  ['001', '002', '003']
```

## Declared column types

Declare the numeric type and the supplier’s missing marker.

```python
reader = qa.formats.Csv(schema={"quantity": pa.int64()})
orders = qa.sources.File(path, format=reader)
rule = qa.rules.Between("quantity", low=1)
suite = qa.Suite(
    "orders",
    dataset=orders,
    checks=[rule],
    missing=qa.Missing([qa.NAN], quantity=["NA"]),
)
rows = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=rows)
check = result.check(rule)
print(f"Passing:  {check.passing}")
print(f"Skipped:  {check.skipped}")
print(f"Invalid:  {check.invalid}")
invalid = rows.invalid(rule).column("quantity").to_pylist()
print(f"Invalid values of quantity:  {invalid}")
```

```text
Passing:  1
Skipped:  1
Invalid:  1
Invalid values of quantity:  ['ten']
```

## Missing values

Bare and quoted empty CSV fields are missing. Quollara recognizes
column-specific text markers before converting a declared column. A conversion
failure counts as invalid for a check that uses the value. The capture view
keeps the original text. After check computation, column warnings give counts.
A delivery schema failure can stop the run earlier.

## Unreadable files

Compare a malformed row with an invalid value in a readable row.

```python
path.write_text("id,quantity\n003,1,extra\n", encoding="utf-8")
malformed = qa.run(suite, runtime=PolarsRuntime())
print(f"Run status:    {malformed.status.value}")
print(f"Error type:    {malformed.error.type.value}")
print(f"Check status:  {malformed.check(rule).status.value}")
```

```text
Run status:    error
Error type:    invalid_data
Check status:  not_run
```

A wrong field count, invalid quoting or undecodable bytes can stop the entire
read. The field-count diagnostic can include up to three row numbers. Set
`delimiter=";"` or `encoding="cp1252"` for a supplier that uses those settings.
CSV defaults to a comma and UTF-8.

CSV accepts integer, floating-point, decimal128, Boolean, date32, timestamp,
time and text declarations. Quollara uses its own conversion rules. A
declaration for an absent column does not create it.

## Parquet and custom readers

Use Parquet to keep the types stored in the file.

```python
pq.write_table(
    pa.table({"quantity": pa.array([5], pa.int32())}),
    "orders.parquet",
)
schema = qa.sources.File("orders.parquet").snapshot().table.schema
print("Columns as read:")
for field in schema:
    print(f"  {field.name}: {field.type}")
```

```text
Columns as read:
  quantity: int32
```

A custom reader implements `quollara.core.format.Format.read(path)`. It
receives a local Path valid for that call, including the selected ZIP member
where applicable. Return a `ReadResult` with the table and reading details. See
[Schema and row count](../deliveries/schema.md) for expected schema comparisons.
