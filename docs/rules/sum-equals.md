# `SumEquals`

<!-- live -->

`SumEquals` reconciles two or more component columns with a total column or
literal. The runtime sums the components and compares them for each eligible
row. Use it to find charges a billing team needs to investigate.

## Exact components

Reconcile integer payment shares against a fixed total.

```python
import quollara as qa

shares = qa.rules.SumEquals(["card", "gift"], 100)
print(
    qa.testing.evaluate(
        shares,
        [{"card": 80, "gift": 20}, {"card": 90, "gift": 20}],
    ).verdicts
)
```

```text
('passes', 'fails')
```

## Trip charges

Compare the component charges with the total on the receipt.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
charges = [
    "fare_amount",
    "extra",
    "mta_tax",
    "tip_amount",
    "tolls_amount",
    "improvement_surcharge",
    "congestion_surcharge",
]
rule = qa.rules.SumEquals(charges, "total_amount", name="charges_add_up")

suite = qa.Suite("green_taxi_trips", dataset=trips, checks=[rule])
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
check = result.check(rule)
print(check.status, check.applies_to, check.failing, check.skipped)
```

```text
failed 56551 7121 3415
```

## Rounded measurements

Add a tolerance in the units used for the floating-point total.

```python
weights = qa.sources.InMemory(
    {
        "item_kg": [1.204, 2.5],
        "box_kg": [0.3, 0.25],
        "shipped_kg": [1.5, 2.76],
    },
    name="shipments",
)
weighed = qa.rules.SumEquals(["item_kg", "box_kg"], "shipped_kg", within=0.01)
shipments = qa.Suite("shipments", dataset=weights, checks=[weighed])
check = qa.run(shipments, runtime=PolarsRuntime()).check(weighed)
print(check.passing, check.failing)
```

```text
2 0
```

## Failing rows

Inspect a discrepancy before deciding which amount needs correction.

```python
for row in failures.for_check(rule).to_pylist():
    print(
        row["lpep_pickup_datetime"],
        round(sum(row[name] for name in charges), 2),
        row["total_amount"],
    )
```

```text
2024-01-01 00:30:20 17.7 16.7
2024-01-01 00:43:41 28.0 24.25
2024-01-01 00:31:56 32.1 28.35
```

A missing component or total skips the row. Invalid arithmetic counts against
the passing share. Integers and decimals compare exactly. Floating-point sums
have a rounding allowance. Use `within` to add a business tolerance and
`mostly` for the passing share. [Numeric comparisons](../conditions.md#numbers)
