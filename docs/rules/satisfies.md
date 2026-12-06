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
print(rule.describe())

suite = qa.Suite("green_taxi_trips", dataset=trips, checks=[rule])
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
check = result.check(rule)
print(check.status, check.applies_to, check.failing, check.skipped)
```

```text
For rows where RatecodeID is 2, fare_amount is 70. Rows are skipped if a missing value leaves the condition undecided.
failed 127 7 0
```

## Failing rows

Inspect a sample of fares that break the requirement.

```python
print(
    failures.for_check(rule).select(["RatecodeID", "fare_amount"]).to_pylist()
)
```

```text
[{'RatecodeID': 2, 'fare_amount': -70.0}, {'RatecodeID': 2, 'fare_amount': -70.0}, {'RatecodeID': 2, 'fare_amount': -70.0}]
```

## Missing inputs

Try a missing amount while its rate code still selects the trip.

```python
import pyarrow as pa

print(
    qa.testing.evaluate(
        rule,
        [{"RatecodeID": 2, "fare_amount": None}],
        schema={"fare_amount": pa.float64()},
    ).verdicts
)
```

```text
('skipped: fare_amount is missing',)
```

An expression failure makes a row invalid. A missing input can leave a decision
missing. The rule can identify a referenced expression when it cannot identify
a specific missing field. A default ID can be simply `satisfies` for a constant
condition. Use distinct names for checks that would collide. Generated wording
can fall back to code. [Conditions in
words](../conditions.md#conditions-in-words) explains when.
