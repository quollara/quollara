# `AllOrNone`

<!-- live -->

`AllOrNone` requires a group of fields to be entirely present or entirely
missing in a row. The check counts partially populated groups after selection.
Use it to validate an optional group without requiring everyone to supply it.

## Optional groups

Try the requirement on a complete, empty and partial group.

```python
import quollara as qa

pair = qa.rules.AllOrNone(["carrier", "tracking"])
rows = [
    {"carrier": "A", "tracking": "123"},
    {"carrier": None, "tracking": None},
    {"carrier": "A", "tracking": None},
]
tried = qa.testing.evaluate(pair, rows)
for row, verdict in zip(rows, tried.verdicts):
    print(f"{row}:  {verdict}")
```

```text
{'carrier': 'A', 'tracking': '123'}:  passes
{'carrier': None, 'tracking': None}:  passes
{'carrier': 'A', 'tracking': None}:  fails
```

## Trip details

Apply the requirement to the fields supplied together on trip records.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
details = [
    "passenger_count",
    "RatecodeID",
    "store_and_fwd_flag",
    "payment_type",
    "congestion_surcharge",
    "trip_type",
]
rule = qa.rules.AllOrNone(details, name="details_together")

suite = qa.Suite("green_taxi_trips", dataset=trips, checks=[rule])
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
check = result.check(rule)
print(f"Status:      {check.status.value}")
print(f"Applies to:  {check.applies_to} rows")
print(f"Failing:     {check.failing}")
print(f"Skipped:     {check.skipped}")
```

```text
Status:      failed
Applies to:  56551 rows
Failing:     3
Skipped:     0
```

## Failing rows

Inspect the selected group on each captured trip.

```python
for row in failures.for_check(rule).to_pylist():
    print({name: row[name] for name in details})
```

```text
{'passenger_count': 1, 'RatecodeID': 99, 'store_and_fwd_flag': 'N', 'payment_type': 1, 'congestion_surcharge': 0.0, 'trip_type': None}
{'passenger_count': 1, 'RatecodeID': 99, 'store_and_fwd_flag': 'N', 'payment_type': 1, 'congestion_surcharge': 0.0, 'trip_type': None}
{'passenger_count': 1, 'RatecodeID': 99, 'store_and_fwd_flag': 'N', 'payment_type': 1, 'congestion_surcharge': 0.0, 'trip_type': None}
```

Supply at least two distinct columns. The suite's missing markers apply to
each. A partially populated row counts once regardless of how many group
members are missing. Use [`NotNull`](not-null.md) for independently mandatory
fields.
