# InSet

<!-- live -->

`InSet(column, values)` checks that a column's values are among the allowed
ones. Over several columns, it checks that each row's combination of values is
an allowed combination.

## Example

New York City's Taxi and Limousine Commission (TLC) publishes a list of the
265 zones its trip records use, as a CSV file. Each zone should be in one
of the TLC's four service zones:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

zones = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv"
)
service_zones = ["Boro Zone", "Yellow Zone", "Airports", "EWR"]
check = qa.rules.InSet("service_zone", service_zones)
suite = qa.Suite("taxi_zones", dataset=zones, checks=[check])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
taxi_zones: FAILED

Summary
  Checks            0 passed, 0 warned, 1 failed, 0 errors (1 check)
  Rows read         265
  Suite version     ced89e323ea9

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
FAILED   in_set:service_zone                                             99.25%       100%         2
         service_zone is one of 'Boro Zone', 'Yellow Zone',
         'Airports', 'EWR'. Rows missing service_zone are skipped.
         2 of 265 values are not in the set

Run
  Run ID            6e5b4529-1d7e-4a0f-b3e3-ad8548f6f298
  Started at        2026-11-24T20:03:13+00:00
  Duration          0.1 s
  Runtime           polars
  Quollara version  0.1.0
```

Two rows are not in any service zone: their service zone is the text `N/A`.
The [failing rows](#failing-rows) show which.

## Several columns

Over several columns, each row's combination must be one of the allowed
combinations. Here a country must be billed in its own currency:

```python
orders = qa.sources.InMemory(
    {"country": ["CA", "US", "CA"], "currency": ["CAD", "USD", "USD"]},
    name="orders",
)
billing = qa.rules.InSet(["country", "currency"], [("CA", "CAD"), ("US", "USD")])
orders_suite = qa.Suite("orders", dataset=orders, checks=[billing])
result = qa.run(orders_suite, runtime=PolarsRuntime())
print(result.check(billing).statement)
print(result.check(billing).failing)
```

```text
(country, currency) is one of ('CA', 'CAD'), ('US', 'USD'). Rows missing any of these values are skipped.
1
```

The third order bills Canada in US dollars. Two single-column checks would
pass that row, since `CA` and `USD` are each allowed on their own; only the
combination is wrong.

## Missing values

A row where the column, or any of the columns, is missing is skipped, and
reported. `None` cannot be one of the allowed values; to require a value, add
[`NotNull`](not-null.md).

## Options

The allowed values are compared as the column stores them, so `1` and `"1"`
differ. Their order does not matter, and does not change the check's version.
`mostly=` tolerates a share of values that are not allowed, and `where=`
limits the check to some rows. The options every rule shares are explained in
[what every check shares](../checks.md).

## Failing rows

The failing rows are the rows whose value, or combination, is not allowed:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(check).to_pylist():
    print(row["LocationID"], row["Borough"], row["Zone"], row["service_zone"])
```

```text
264 Unknown N/A N/A
265 N/A Outside of NYC N/A
```

They are the last two rows of the list: a zone for places that are not
known, and one for places outside New York City.
[`NotInSet`](not-in-set.md) is the opposite rule, for values that are
forbidden, such as these placeholders.
