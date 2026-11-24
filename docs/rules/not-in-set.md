# NotInSet

<!-- live -->

`NotInSet(column, values)` checks that a column's values are none of the
forbidden ones. Over several columns, it checks that no row has a forbidden
combination. It suits values that stand in for missing or unknown data, such
as a placeholder email, a test account, or a location of `(0, 0)`.

## Example

New York City's Taxi and Limousine Commission (TLC) publishes a list of the
265 zones its trip records use, as a CSV file. A list like this often holds
placeholders, written where a value is not known, and checks downstream should
not mistake them for real boroughs and zones:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

zones = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv"
)
placeholders = ["Unknown", "N/A"]
real_borough = qa.rules.NotInSet("Borough", placeholders)
real_zone = qa.rules.NotInSet("Zone", placeholders)
suite = qa.Suite("taxi_zones", dataset=zones, checks=[real_borough, real_zone])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
taxi_zones: FAILED

Summary
  Checks            0 passed, 0 warned, 2 failed, 0 errors (2 checks)
  Rows read         265
  Suite version     427b6150f1b6

Data
  Dataset           taxi_zone_lookup.csv
  Source            https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv
  Source kind       file
  Data as of        2026-11-24T20:03:13+00:00
  Modified at       2024-02-22T21:33:00+00:00
  Fingerprint       sha256 1a99e105092230f8620f301edcca7f80d3080642ff404d28ed957d3fa222c8ed (file)
  Consistency       copy
  Source format     csv
  Source encoding   utf-8
  Source delimiter  ,
  Missing           no value, or not a number

Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   not_in_set:Borough                                              99.25%       100%         2
         Borough is none of 'Unknown', 'N/A'. Rows missing Borough
         are skipped.
         2 of 265 values are forbidden
FAILED   not_in_set:Zone                                                 99.62%       100%         1
         Zone is none of 'Unknown', 'N/A'. Rows missing Zone are
         skipped.
         1 of 265 values is forbidden

Run
  Run ID            ce5d9d18-9d56-466e-aeb5-a96821a42343
  Started at        2026-11-24T20:03:13+00:00
  Duration          0.09 s
  Runtime           polars
  Quollara version  0.1.0
```

Two rows have a placeholder for a borough, and one of them for a zone too.
The [failing rows](#failing-rows) show which.

## Several columns

Over several columns, no row may have a forbidden combination. A location of
`(0, 0)` is a common placeholder for a place that is not known, while a
latitude of 0 alone is a real place on the equator:

```python
stores = qa.sources.InMemory(
    {"latitude": [43.65, 0.0, 0.0], "longitude": [-79.38, 9.5, 0.0]},
    name="stores",
)
real_place = qa.rules.NotInSet(["latitude", "longitude"], [(0.0, 0.0)])
stores_suite = qa.Suite("stores", dataset=stores, checks=[real_place])
result = qa.run(stores_suite, runtime=PolarsRuntime())
print(result.check(real_place).statement)
print(result.check(real_place).failing)
```

```text
(latitude, longitude) is not (0.0, 0.0). Rows missing any of these values are skipped.
1
```

Only the third store, at `(0, 0)`, fails; the second is on the equator.

## Missing values

A row where the column, or any of the columns, is missing is skipped, and
reported. `None` cannot be one of the forbidden values; to require a value,
add [`NotNull`](not-null.md).

## Options

The forbidden values are compared as the column stores them, and their order
does not change the check's version. `mostly=` tolerates a share of forbidden
values, and `where=` limits the check to some rows. The options every rule
shares are explained in [what every check shares](../checks.md).

## Failing rows

The failing rows are the rows whose value, or combination, is forbidden:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(real_borough).to_pylist():
    print(row["LocationID"], row["Borough"], row["Zone"], row["service_zone"])
```

```text
264 Unknown N/A N/A
265 N/A Outside of NYC N/A
```

[`InSet`](in-set.md) is the opposite rule, for values that must be among the
allowed ones.
