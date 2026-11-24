# SumEquals

<!-- live -->

`SumEquals(columns, total)` checks that, in each row, columns add up to a
column or to a number. It suits amounts that must reconcile, such as
`subtotal + tax = total`, and shares that add up to 100.

## Example

The green taxi trips of January 2024, which New York City's Taxi and
Limousine Commission (TLC) publishes, the data of
[your first real run](../getting-started.md), record each trip's charges and
its total. The charges should add up to the total. (`ehail_fee` is left out:
it is empty in every trip, as [`Absent`](absent.md) shows.)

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
adds_up = qa.rules.SumEquals(charges, "total_amount", name="charges_add_up")
suite = qa.Suite("green_taxi_trips", dataset=trips, checks=[adds_up])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
green_taxi_trips: FAILED

Summary
  Checks            0 passed, 0 warned, 1 failed, 0 errors (1 check)
  Rows read         56551
  Suite version     aa6ecfa7666f

Data
  Dataset           green_tripdata_2024-01.parquet
  Source            https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet
  Source kind       file
  Data as of        2026-11-24T20:03:21+00:00
  Modified at       2024-03-21T15:35:45+00:00
  Fingerprint       sha256 1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad (file)
  Consistency       copy
  Source format     parquet
  Missing           no value, or not a number

Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   charges_add_up                                                   86.6%       100%      7121
         fare_amount + extra + mta_tax + tip_amount + tolls_amount +
         improvement_surcharge + congestion_surcharge =
         total_amount. Rows missing any of these values are skipped.
         7121 of 53136 rows do not add up
         3415 rows skipped: congestion_surcharge is missing

Run
  Run ID            4174b496-d528-4765-bbbb-c00e76a723cb
  Started at        2026-11-24T20:03:19+00:00
  Duration          1.92 s
  Runtime           polars
  Quollara version  0.1.0
```

The charges of 7,121 trips do not add up to their total. The check has a
`name=`, which the report shows in place of the ID made from its eight
columns. The 3,415 trips
that have no congestion surcharge are skipped, since a sum with a missing
value is not known. The [failing rows](#failing-rows) show by how much the
first trips are off.

A total can also be a number, such as payment shares that add up to 100:

```python
shares = qa.rules.SumEquals(["card_pct", "gift_pct"], 100)
print(shares.describe())
```

```text
card_pct + gift_pct = 100. Rows missing any of these values are skipped.
```

## Numbers

Integers and decimals add exactly, so a sum is off by a cent only when the
data is. A sum that does not fit its type, such as an integer overflow, makes
its row invalid, and the check counts it against what it requires.

Floats are compared up to float rounding: the difference that storing and
adding them can cause, which grows with their size, as
[conditions](../conditions.md#numbers) explains. Where the data rounds too,
such as a total kept to the cent, give `within=`, a tolerance added to that:

```python
weights = qa.sources.InMemory(
    {"item_kg": [1.204, 2.5], "box_kg": [0.3, 0.25], "shipped_kg": [1.5, 2.76]},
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

The first shipment is 4 grams off, within the tolerance, and the second 10
grams, at its edge. Integers and decimals are exact, and refuse `within=`. The
check's sentence does not say "up to float rounding", since the columns'
types are known only when the data is read.

## Missing values

A row where any of the values is missing is skipped, and reported. To require
the values, add [`NotNull`](not-null.md) for each column.

## Options

`mostly=` tolerates a share of rows that do not add up, and `where=` limits
the check to some rows. The options every rule shares are explained in
[what every check shares](../checks.md).

## Failing rows

The failing rows are the rows that do not add up. Here are the first three,
each with its charges added up and its total:

```python
failures = qa.FailingRows(limit=3)
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(adds_up).to_pylist():
    added = round(sum(row[name] for name in charges), 2)
    print(row["lpep_pickup_datetime"], added, row["total_amount"])
```

```text
2024-01-01 00:30:20 17.7 16.7
2024-01-01 00:43:41 28.0 24.25
2024-01-01 00:31:56 32.1 28.35
```

Each of these totals is less than its charges add up to. Whether the total
or a charge is wrong, the check cannot say; it finds the trips to look at.
To compare one column with another, use [`ColumnsEqual`](columns-equal.md).
