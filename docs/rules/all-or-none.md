# AllOrNone

<!-- live -->

`AllOrNone(columns)` checks that, in each row, the columns are all present or
all missing. It suits values that only make sense together, such as a
promotion's start and end, or the parts of an address.

## Example

The green taxi trips of January 2024, which New York City's Taxi and
Limousine Commission (TLC) publishes, the data of
[your first real run](../getting-started.md), have 3,415 trips with no
passenger count. Those trips lack several other details too, so a team can
check that these details are recorded together or not at all:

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
together = qa.rules.AllOrNone(details, name="details_together")
suite = qa.Suite("green_taxi_trips", dataset=trips, checks=[together])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
green_taxi_trips: FAILED

Summary
  Checks            0 passed, 0 warned, 1 failed, 0 errors (1 check)
  Rows read         56551
  Suite version     c3643a422c70

Data
  Dataset           green_tripdata_2024-01.parquet
  Source            https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2024-01.parquet
  Source kind       file
  Data as of        2026-11-24T20:03:10+00:00
  Modified at       2024-03-21T15:35:45+00:00
  Fingerprint       sha256 1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad (file)
  Consistency       copy
  Source format     parquet
  Missing           no value, or not a number

Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   details_together                                                99.99%       100%         3
         passenger_count, RatecodeID, store_and_fwd_flag,
         payment_type, congestion_surcharge and trip_type are all
         present or all missing
         3 of 56551 rows have some of the columns, not all

Run
  Run ID            33af9fa2-bf06-41dc-9868-eca352aa07f4
  Started at        2026-11-24T20:03:08+00:00
  Duration          1.58 s
  Runtime           polars
  Quollara version  0.1.0
```

Most trips have all six details, and 3,415 have none, so they pass. Three
trips have some of them but not all, so they fail. The check has a `name=`,
which the report shows in place of the ID made from its six columns.

## Missing values

`AllOrNone` judges missing values, so it skips no row. To require the values,
use [`NotNull`](not-null.md) for each column; to require them missing, use
[`Absent`](absent.md).

## Options

`mostly=` tolerates a share of rows with some values but not all, and
`where=` limits the check to some rows. The options every rule shares are
explained in [what every check shares](../checks.md).

## Failing rows

The failing rows are the rows with some of the values but not all:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(together).to_pylist():
    print([row[name] for name in details])
```

```text
[1, 99, 'N', 1, 0.0, None]
[1, 99, 'N', 1, 0.0, None]
[1, 99, 'N', 1, 0.0, None]
```

Each of the three has every detail but `trip_type`, and each has the rate
code 99: they are the only trips of the month whose rate code is not one of
1 to 6.
