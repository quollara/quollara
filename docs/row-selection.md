# Row selection

<!-- live -->

A where condition selects the population for a check or a whole suite. A suite
selection applies to the held rows before checks run. Each check can narrow
that population again. Choose the population that matches the business
question, such as fares paid by card or cash.

## One check

Compare paid fares with the full January file.

```python
import quollara as qa
from quollara.core import ir
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
paid = ir.col("payment_type").is_in([1, 2])
suite = qa.Suite(
    "green_taxi_trips",
    dataset=trips,
    checks=[
        qa.rules.Between("fare_amount", 0, None),
        qa.rules.Between("fare_amount", 0, None, where=paid, name="paid_fare"),
    ],
)
for check in qa.run(suite, runtime=PolarsRuntime()).checks:
    print(check.check_id, check.status, check.applies_to, check.failing)
    print("   ", check.statement)
```

```text
between:fare_amount failed 56551 182
    fare_amount is at least 0. Rows missing fare_amount are skipped.
paid_fare passed 52573 0
    For rows where payment_type is one of 1, 2, fare_amount is at least 0. Rows missing fare_amount are skipped.
```

A false or missing decision excludes a row. A condition that fails to evaluate
on a row counts that row as invalid for the check. Use distinct names for
otherwise identical check IDs.

## Full suite

Select a calendar interval for all checks.

```python
from datetime import datetime

in_january = ir.col("lpep_pickup_datetime").ge(datetime(2024, 1, 1)) & ir.col(
    "lpep_pickup_datetime"
).lt(datetime(2024, 2, 1))
january = qa.Suite(
    "green_taxi_trips",
    dataset=trips,
    where=in_january,
    checks=[qa.rules.NotNull("passenger_count")],
)
result = qa.run(january, runtime=PolarsRuntime())
print(result.row_count)
print(result.where)
print(result.slice)
```

```text
56549
lpep_pickup_datetime ≥ 2024-01-01 00:00:00 and lpep_pickup_datetime < 2024-02-01 00:00:00
None
```

Use an exclusive next-month boundary to include the whole final day. A suite
selection must be a supported row-local expression. Arithmetic and cross-row
duplicate comparisons cannot select the suite's input. A missing selection
column can stop the read. A suite with a delivery takes its selection from the
availability adapter and cannot also declare suite `where=`.

## The record of the rows asked for

Inspect the slice when the selection is an equality.

```python
vendor = qa.Suite(
    "green_taxi_trips",
    dataset=trips,
    where=ir.col("VendorID").eq(2),
    checks=[qa.rules.NotNull("passenger_count")],
)
result = qa.run(vendor, runtime=PolarsRuntime())
print(result.row_count, result.slice)
```

```text
49213 {'VendorID': 2}
```

One literal equality per distinct column, joined only by AND, gives a
column/value slice. A range gives None. An unfiltered run has an empty slice.
For files, CKAN and in-memory data, selection follows acquisition. Database
predicates can reduce the rows checked. Snowflake still pins the read with a
whole-table count. See the [source pages](sources/README.md) for
engine-specific work.

## Invalid selection values

Compare missing, false and invalid inputs to the same condition.

```python
from pathlib import Path
import pyarrow as pa

Path("orders.csv").write_text(
    "id,qty\n1,3\n2,bad\n3,\n4,0\n",
    encoding="utf-8",
)
orders = qa.sources.File(
    "orders.csv",
    format=qa.formats.Csv(schema={"qty": pa.int64()}),
)
positive = ir.col("qty").gt(0)
for sample in (
    qa.Suite(
        "orders",
        dataset=orders,
        checks=[qa.rules.NotNull("id", where=positive)],
    ),
    qa.Suite(
        "orders",
        dataset=orders,
        where=positive,
        checks=[qa.rules.NotNull("id")],
    ),
):
    check = qa.run(sample, runtime=PolarsRuntime()).checks[0]
    print(check.applies_to, check.passing, check.invalid)
```

```text
2 1 1
2 1 1
```

For a suite selection on a declared CSV column, Polars retains a conversion
failure as invalid for the checks. A check can therefore count an invalid
selection input even when its own rule reads a different column.

## Duplicates across days

Include the earlier comparison rows in the suite and express the current-day
requirement inside the check.

```python
from datetime import date, timedelta

events = qa.sources.InMemory(
    {
        "event_id": [1, 2, 3, 3, None, 4],
        "day": [date(2026, 10, 26)] * 3 + [date(2026, 10, 27)] * 3,
    },
    name="events",
)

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
print(qa.run(recent, runtime=PolarsRuntime()).check("new_ids_are_new").failing)
```

```text
1
```
