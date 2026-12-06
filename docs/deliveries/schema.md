# Schema and row count

<!-- live -->

After a delivery is found and read, the run compares it with two more parts
of its contract: the expected schema, which is the columns with their types
and order, and the minimum row count. A producer that renames, adds or
retypes a column, or sends a nearly empty file, then fails the delivery
before any check reads a wrong column.

## Write the expected schema

`qa.Schema` lists the columns the delivery must have, in order, with their
types. This contract is for the New York green taxi trips, a public monthly
Parquet file.

```python
from datetime import date

import pyarrow as pa

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

TLC = "https://d37ci6vzurychx.cloudfront.net/trip-data"
AGREED_COLUMNS = qa.Schema([
    ("VendorID", pa.int32()),
    ("lpep_pickup_datetime", pa.timestamp("us")),
    ("lpep_dropoff_datetime", pa.timestamp("us")),
    ("store_and_fwd_flag", pa.string()),
    ("RatecodeID", pa.int64()),
    ("PULocationID", pa.int32()),
    ("DOLocationID", pa.int32()),
    ("passenger_count", pa.int64()),
    ("trip_distance", pa.float64()),
    ("fare_amount", pa.float64()),
    ("extra", pa.float64()),
    ("mta_tax", pa.float64()),
    ("tip_amount", pa.float64()),
    ("tolls_amount", pa.float64()),
    ("ehail_fee", pa.float64()),
    ("improvement_surcharge", pa.float64()),
    ("total_amount", pa.float64()),
    ("payment_type", pa.int64()),
    ("trip_type", pa.int64()),
    ("congestion_surcharge", pa.float64()),
])


def monthly_trips(month: date, schema: qa.Schema = AGREED_COLUMNS) -> qa.Suite:
    """Declares the checks of one month's trip file.

    Args:
        month: The first day of the month the file is for.
        schema: The columns and types the file must have.

    Returns:
        A suite whose delivery is that month's file.
    """
    return qa.Suite(
        "green_taxi_trips",
        dataset=qa.sources.File(f"{TLC}/green_tripdata_{month:%Y-%m}.parquet"),
        delivery=qa.Delivery(
            availability=qa.delivery.File(month=month),
            expected_schema=schema,
        ),
        checks=[qa.rules.NotNull("lpep_pickup_datetime")],
    )


january = qa.run(monthly_trips(date(2024, 1, 1)), runtime=PolarsRuntime())
print(f"Expected schema:  {january.delivery.expected_schema.status.value}")
print(f"Rows:             {january.row_count}")
```

```text
Expected schema:  passed
Rows:             56551
```

## Choose the types to write

Write the types the source gives when it is read. A Parquet file gives the
types it stores. A warehouse gives the types of its table, and an engine can
give a wider integer or a different timestamp type for the same column. A CSV
file has no types of its own: declare them in its format, such as
`qa.formats.Csv(schema={"price": pa.float64()})`, or its columns are read as
text. A value that cannot be read as its declared type then fails the
expected schema as invalid values. To see the types of a delivery, read it
once and print its columns:

```python
print("Columns as read:")
for column in january.source.columns[:4]:
    print(f"  {column.column_name}: {column.data_type}")
```

```text
Columns as read:
  VendorID: int32
  lpep_pickup_datetime: timestamp[us]
  lpep_dropoff_datetime: timestamp[us]
  store_and_fwd_flag: large_string
```

A schema compares what a type holds, not how it is stored: `string` and
`large_string` are the same, so `pa.string()` in the contract matches
`large_string` here. Timestamps of any unit with the same time zone are the
same. Integer width, float width, decimal precision and scale, and time zones
count. Column names are exact: case and spaces count.

Agree on the contract with the producer, then write it down. Do not copy it
from the latest file, or the contract changes whenever the file does.

## A month whose columns changed

A year later, the producer adds a column. The January 2025 file fails the
same contract, and the message names the column.

```python
result = qa.run(monthly_trips(date(2025, 1, 1)), runtime=PolarsRuntime())
step = result.delivery.expected_schema
print(f"Run status:       {result.status.value}")
print(f"Expected schema:  {step.status.value}")
print(f"  Reason:         {step.reason}")
print(f"  Message:        {step.message}")
for mismatch in result.delivery.schema_mismatches:
    print(f"  Mismatch:       {mismatch.kind} {mismatch.column_name}")
```

```text
Run status:       failed
Expected schema:  failed
  Reason:         columns_mismatch
  Message:        extra column cbd_congestion_fee
  Mismatch:       column_extra cbd_congestion_fee
```

If the new column is part of the agreement, accept extra columns with
`extra="allow"`. The agreed columns are still required, with their types.

```python
open_to_new = qa.Schema(AGREED_COLUMNS.columns, extra="allow")
result = qa.run(
    monthly_trips(date(2025, 1, 1), open_to_new),
    runtime=PolarsRuntime(),
)
print(f"Run status:       {result.status.value}")
print(f"Expected schema:  {result.delivery.expected_schema.status.value}")
```

```text
Run status:       passed
Expected schema:  passed
```

By default, the columns must be in the order you wrote them. Use
`order="any"` when the order does not matter. Each difference is a schema
mismatch in the result and the record: a missing column, an extra column, a
different type, invalid values, or a different order.

## Set the minimum row count

`min_rows` is the fewest rows a delivery must hold. It is 1 by default, so an
empty file fails. Raise it to catch a delivery that is much smaller than
usual.

```python
small = qa.Suite(
    "green_taxi_trips",
    dataset=qa.sources.File(f"{TLC}/green_tripdata_2024-01.parquet"),
    delivery=qa.Delivery(
        availability=qa.delivery.File(month=date(2024, 1, 1)),
        min_rows=60_000,
    ),
    checks=[qa.rules.NotNull("lpep_pickup_datetime")],
)
result = qa.run(small, runtime=PolarsRuntime())
rows = result.delivery.rows
print(f"Rows step:  {rows.status.value}")
print(f"  Reason:   {rows.reason}")
print(f"  Message:  {rows.message}")
```

```text
Rows step:  failed
  Reason:   rows_too_few
  Message:  holds 56551 rows; at least 60000 rows expected
```

With `min_rows=0`, an empty delivery that can be read passes. A table
partition still needs one row to pass availability.
