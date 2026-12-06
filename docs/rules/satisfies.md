# Satisfies

<!-- live -->

Satisfies applies a condition written for a business requirement. A true
decision passes, a false decision fails and a missing decision skips the row.
Use a check-level selection to express when a requirement applies, such as a
flat fare for a specific rate code.

## Fare condition

Select the rate code covered by the fare agreement.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
from quollara.core import ir

rule = qa.rules.Satisfies(
    ir.col("fare_amount").eq(70),
    where=ir.col("RatecodeID").eq(2),
    name="jfk_flat_fare",
)
print(f"Statement:  {rule.describe()}")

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
Statement:  For rows where RatecodeID is 2, fare_amount is 70. Rows are skipped if a missing value leaves the condition undecided.
Status:      failed
Applies to:  127 rows
Failing:     7
Skipped:     0
```

## Failing rows

Inspect a sample of fares that break the requirement.

```python
failing = failures.for_check(rule).select(["RatecodeID", "fare_amount"])
print("Failing rows:")
for row in failing.to_pylist():
    print(f"  {row}")
```

```text
Failing rows:
  {'RatecodeID': 2, 'fare_amount': -70.0}
  {'RatecodeID': 2, 'fare_amount': -70.0}
  {'RatecodeID': 2, 'fare_amount': -70.0}
```

## Missing inputs

Try a missing amount while its rate code still selects the trip.

```python
import pyarrow as pa

row = {"RatecodeID": 2, "fare_amount": None}
tried = qa.testing.evaluate(rule, [row], schema={"fare_amount": pa.float64()})
print(f"{row}:  {tried.verdicts[0]}")
```

```text
{'RatecodeID': 2, 'fare_amount': None}:  skipped: fare_amount is missing
```

An expression failure makes a row invalid. A missing input can leave a decision
missing. The rule can identify a referenced expression when it cannot identify
a specific missing field. A default ID can be simply `satisfies` for a constant
condition. Use distinct names for checks that would collide. Generated wording
can fall back to code. [Conditions in
words](../conditions/write.md#conditions-in-words) explains when.
