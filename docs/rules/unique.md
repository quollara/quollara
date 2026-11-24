# Unique

<!-- live -->

`Unique(columns)` checks that no two rows share a value, or a key across
several columns.

## Example

New York City's Taxi and Limousine Commission (TLC) publishes a list of the
265 zones its trip records use, as a CSV file: each zone's ID, borough, name
and service zone. Each ID should appear once, and so should each name, so
that a zone can be found by either:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

zones = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv"
)
one_id = qa.rules.Unique("LocationID")
one_name = qa.rules.Unique("Zone")
suite = qa.Suite("taxi_zones", dataset=zones, checks=[one_id, one_name])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
taxi_zones: FAILED

Summary
  Checks            1 passed, 0 warned, 1 failed, 0 errors (2 checks)
  Rows read         265
  Suite version     000d62bfe996

Data
  Dataset           taxi_zone_lookup.csv
  Source            https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv
  Source kind       file
  Data as of        2026-11-24T20:03:23+00:00
  Modified at       2024-02-22T21:33:00+00:00
  Fingerprint       sha256 1a99e105092230f8620f301edcca7f80d3080642ff404d28ed957d3fa222c8ed (file)
  Consistency       copy
  Source format     csv
  Source encoding   utf-8
  Source delimiter  ,
  Missing           no value, or not a number

Checks
Status   Check                                                        Observed   Required   Failing
───────────────────────────────────────────────────────────────────────────────────────────────────
PASSED   unique:LocationID                                                100%       100%         0
         LocationID is unique. Rows missing LocationID are skipped.
FAILED   unique:Zone                                                    98.11%       100%         5
         Zone is unique. Rows missing Zone are skipped.
         5 of 265 rows have a duplicate

Run
  Run ID            b8978143-3715-4e8c-8486-f7f7ef96f63d
  Started at        2026-11-24T20:03:23+00:00
  Duration          0.09 s
  Runtime           polars
  Quollara version  0.1.0
```

Every ID is unique, but five rows share a name with another row. Every row
whose key appears more than once fails, so a name used twice counts as two
failing rows.

A key can span several columns: `Unique(["Borough", "Zone"])` checks that a
name appears once in each borough, and its ID names both columns, as in
`unique:Borough,Zone`.

## Missing values

A row with a missing value in any key column is skipped, and reported. To
require the key, add [`NotNull`](not-null.md) for each of its columns.

## Options

With `where=`, the check compares only the rows in scope, so a key may repeat
between a row in scope and one outside it. `mostly=` tolerates a share of rows
whose key is not unique. The options every rule shares are explained in
[what every check shares](../checks.md).

The order of the key's columns is the order you give, and the check's ID names
them in that order.

## Failing rows

The failing rows are every row of every repeated key:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(one_name).to_pylist():
    print(row["LocationID"], row["Borough"], row["Zone"])
```

```text
56 Queens Corona
57 Queens Corona
103 Manhattan Governor's Island/Ellis Island/Liberty Island
104 Manhattan Governor's Island/Ellis Island/Liberty Island
105 Manhattan Governor's Island/Ellis Island/Liberty Island
```

Corona is the name of two zones in Queens, and three zones in Manhattan share
the name of the islands in New York Harbor. Whether that is a fault is for
the team to decide: here the ID is the key, and the name is not.
