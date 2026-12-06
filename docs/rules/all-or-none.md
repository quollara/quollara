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
print(qa.testing.evaluate(pair, rows).verdicts)
```

```text
('passes', 'passes', 'fails')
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
print(check.status, check.applies_to, check.failing, check.skipped)
```

```text
failed 56551 3 0
```

## Failing rows

Inspect the selected group on each captured trip.

```python
for row in failures.for_check(rule).to_pylist():
    print([row[name] for name in details])
```

```text
[1, 99, 'N', 1, 0.0, None]
[1, 99, 'N', 1, 0.0, None]
[1, 99, 'N', 1, 0.0, None]
```

Supply at least two distinct columns. The suite's missing markers apply to
each. A partially populated row counts once regardless of how many group
members are missing. Use [`NotNull`](not-null.md) for independently mandatory
fields.
