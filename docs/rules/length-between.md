# LengthBetween

<!-- live -->

`LengthBetween(column, low=, high=)` checks that a text column's values have a
number of characters within bounds. Both bounds are included, either may be
left out, and equal bounds require that exact length.

## Example

New York City's Taxi and Limousine Commission (TLC) publishes a list of the
265 zones its trip records use, as a CSV file. Say a team shows each zone's
name on a map label that holds 40 characters:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

zones = qa.sources.File(
    "https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv"
)
fits = qa.rules.LengthBetween("Zone", 1, 40)
suite = qa.Suite("taxi_zones", dataset=zones, checks=[fits])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
taxi_zones: FAILED

Summary
  Checks            0 passed, 0 warned, 1 failed, 0 errors (1 check)
  Rows read         265
  Suite version     c81b0ac68164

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
FAILED   length_between:Zone                                             98.87%       100%         3
         Zone has 1 to 40 characters. Rows missing Zone are skipped.
         3 of 265 values do not have 1 to 40 characters; lengths
         range from 3 to 45

Run
  Run ID            b29408bd-fe0a-4ab1-b6b7-68d510285627
  Started at        2026-11-24T20:03:13+00:00
  Duration          0.11 s
  Runtime           polars
  Quollara version  0.1.0
```

Three names are longer than 40 characters, and the report says what lengths
the names take: from 3 to 45 characters.

## Characters

A character is a Unicode code point, counted the same way on every runtime, so
`é` counts as one character, not as the two bytes it takes in UTF-8. Empty
text is a value with no characters, not a missing value, so a low bound of 1
fails it. Equal bounds require an exact length:

```python
code = qa.rules.LengthBetween("code", 2, 2)
print(code.describe())
names = [{"name": "Café"}, {"name": ""}, {"name": None}]
print(qa.testing.evaluate(qa.rules.LengthBetween("name", 1, 4), names).verdicts)
```

```text
code has exactly 2 characters. Rows missing code are skipped.
('passes', 'fails', 'skipped: name is missing')
```

`Café` has four characters, so it passes; the empty name fails; and the
missing name is skipped.

## Missing values

A row where the column is missing is skipped, and reported. To require a
value, add [`NotNull`](not-null.md).

## Options

`mostly=` tolerates a share of values of another length, and `where=` limits
the check to some rows. The options every rule shares are explained in
[what every check shares](../checks.md).

## Failing rows

The failing rows are the rows whose value has another length:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(fits).to_pylist():
    print(row["LocationID"], row["Zone"], len(row["Zone"]))
```

```text
103 Governor's Island/Ellis Island/Liberty Island 45
104 Governor's Island/Ellis Island/Liberty Island 45
105 Governor's Island/Ellis Island/Liberty Island 45
```

To check the characters themselves, use [`Matches`](matches.md).
