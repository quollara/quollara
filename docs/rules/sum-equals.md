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
payments = [{"card": 80, "gift": 20}, {"card": 90, "gift": 20}]
tried = qa.testing.evaluate(shares, payments)
for row, verdict in zip(payments, tried.verdicts):
    print(f"{row}:  {verdict}")
```

```text
{'card': 80, 'gift': 20}:  passes
{'card': 90, 'gift': 20}:  fails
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
print(f"Status:      {check.status.value}")
print(f"Applies to:  {check.applies_to} rows")
print(f"Failing:     {check.failing}")
print(f"Skipped:     {check.skipped}")
```

```text
Status:      failed
Applies to:  56551 rows
Failing:     7121
Skipped:     3415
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
print(f"Passing:  {check.passing}")
print(f"Failing:  {check.failing}")
```

```text
Passing:  2
Failing:  0
```

## Failing rows

Inspect a discrepancy before deciding which amount needs correction.

```python
for row in failures.for_check(rule).to_pylist():
    print(f"Pickup:  {row['lpep_pickup_datetime']}")
    print(f"  Sum of charges:  {round(sum(row[name] for name in charges), 2)}")
    print(f"  Total amount:    {row['total_amount']}")
```

```text
Pickup:  2024-01-01 00:30:20
  Sum of charges:  17.7
  Total amount:    16.7
Pickup:  2024-01-01 00:43:41
  Sum of charges:  28.0
  Total amount:    24.25
Pickup:  2024-01-01 00:31:56
  Sum of charges:  32.1
  Total amount:    28.35
```

A missing component or total skips the row. Invalid arithmetic counts against
the passing share. Integers and decimals compare exactly. Floating-point sums
have a rounding allowance. Use `within` to add a business tolerance and
`mostly` for the passing share. [Numeric comparisons](../conditions/write.md#numbers)
