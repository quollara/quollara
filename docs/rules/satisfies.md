# Satisfies

<!-- live -->

`Satisfies(condition)` checks that every row satisfies a condition of your
own. Use it for what no other rule says. [Conditions](../conditions.md)
explains how to build one, across columns, inside nested values, and with
dates and arithmetic.

## Example

The green taxi trips of January 2024, which New York City's Taxi and
Limousine Commission (TLC) publishes, the data of
[your first real run](../getting-started.md), give each trip a rate code. The
TLC gives the code 2 to trips to or from JFK Airport, which have a flat fare. No
built-in rule says "where the rate code is 2, the fare is 70", so this is a
condition of your own:

```python
import quollara as qa
from quollara.core import ir
from quollara.runtimes.polars import PolarsRuntime

trips = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet"
)
flat_fare = qa.rules.Satisfies(
    ir.col("fare_amount").eq(70),
    where=ir.col("RatecodeID").eq(2),
    name="jfk_flat_fare",
)
suite = qa.Suite("green_taxi_trips", dataset=trips, checks=[flat_fare])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
green_taxi_trips: FAILED

Summary
  Checks            0 passed, 0 warned, 1 failed, 0 errors (1 check)
  Rows read         56551
  Suite version     9059aa2fb146

Data
  Dataset           green_tripdata_2024-01.parquet
  Source            https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet
  Source kind       file
  Data as of        2026-11-24T20:03:18+00:00
  Modified at       2024-03-21T15:35:45+00:00
  Fingerprint       sha256 1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad (file)
  Consistency       copy
  Source format     parquet
  Missing           no value, or not a number

Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   jfk_flat_fare                                                   94.49%       100%         7
         For rows where RatecodeID is 2, fare_amount is 70. Rows are
         skipped if a missing value leaves the condition undecided.
         7 of 127 rows do not satisfy it
         applies to 127 of 56551 rows

Run
  Run ID            2358b7a8-2791-4b70-858a-aec4d9af6d14
  Started at        2026-11-24T20:03:16+00:00
  Duration          1.36 s
  Runtime           polars
  Quollara version  0.1.0
```

The check applies to the 127 trips with the rate code 2, and seven of them
do not have a fare of 70. The [failing rows](#failing-rows) show which.

## Words

Each condition describes itself in words, which the report shows as the
check's sentence, so you can confirm it says what you meant.
[Conditions in words](../conditions.md#conditions-in-words) shows how
negations, counts and list conditions read. A condition without words shows
as code; give such a check a `description=`.

## Missing values

A row where the condition cannot be decided, because a value it needs is
missing, is skipped, and reported with the columns that were missing. To
require a value, add [`NotNull`](not-null.md).

## Options

Every `Satisfies` check is named `satisfies:` and the columns it reads, so
give each check `name=`, as in the example, to tell them apart. `where=`, as
in the example, limits the check to some rows, and the report says how many
it applied to. `mostly=`
tolerates a share of rows that do not satisfy the condition. The options
every rule shares are explained in [what every check shares](../checks.md).

## Failing rows

The failing rows are the rows that do not satisfy the condition:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(flat_fare).to_pylist():
    print(row["lpep_pickup_datetime"], row["RatecodeID"], row["fare_amount"])
```

```text
2024-01-03 18:52:01 2 -70.0
2024-01-04 07:19:20 2 -70.0
2024-01-09 11:35:25 2 -70.0
2024-01-11 16:54:47 2 0.0
2024-01-11 16:54:47 2 0.0
2024-01-22 13:53:24 2 -70.0
2024-01-28 20:49:53 2 -70.0
```

Five are the flat fare with a minus sign, and two are 0.

Before writing a condition, look through [the built-in rules](README.md): a
rule says its promise in fewer words, and its report explains a failure in its
own terms.
