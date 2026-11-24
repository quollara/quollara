# DateFormat

`DateFormat(column, format)` checks that a text column's values are real dates
written in a format. A value passes when it has the format's exact shape, each
part is within its range, and its day is a real day of its month and year.

## Example

Order dates are written day first, as `DD/MM/YYYY`:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {"order_date": ["01/09/2026", "31/09/2026", " 01/09/2026", "2026-09-01", None]},
    name="orders",
)
written = qa.rules.DateFormat("order_date", "%d/%m/%Y")
suite = qa.Suite("orders", dataset=orders, checks=[written])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
orders: FAILED

Summary
  Checks            0 passed, 0 warned, 1 failed, 0 errors (1 check)
  Rows read         5
  Suite version     8fab6222d7e8

Data
  Dataset           orders
  Source            in-memory dict
  Source kind       in memory
  Data as of        2026-11-24T20:03:13+00:00
  Fingerprint       unavailable
  Consistency       shared memory
  Missing           no value, or not a number

Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   date_format:order_date                                             25%       100%         3
         order_date is a date written DD/MM/YYYY. Rows missing
         order_date are skipped.
         3 of 4 values are not dates written DD/MM/YYYY
         1 row skipped: order_date is missing

Run
  Run ID            f83bc561-b76d-4a0e-837a-3d634b1fe07e
  Started at        2026-11-24T20:03:13+00:00
  Duration          0 s
  Runtime           polars
  Quollara version  0.1.0
```

September has no 31st day. The third value starts with a space, so it does not
have the format's exact shape, and the fourth is written another way.

## Formats

A format is made of fixed-width parts: `%Y`, four digits; `%m`, `%d`, `%H`,
`%M` and `%S`, two digits each; and `%%` for a percent sign. Letters, spaces
and the characters `- / . : , _` may stand between them, as in `"%d/%m/%Y"` or
`"%Y-%m-%dT%H:%M:%S"`. The default is `%Y-%m-%d`.

Two-digit years are refused, because they guess a century, and so are month
names, because they depend on a language. Every runtime checks the same way,
and none parses the format itself, so a date means the same on every engine.

This rule is for text. A column read with a declared date type is a date
already, and needs no format.

## Missing values

A row where the column is missing is skipped, and reported. To require a
value, add [`NotNull`](not-null.md).

## Options

`mostly=` tolerates a share of values that are not such dates, and `where=`
limits the check to some rows. The options every rule shares are explained in
[what every check shares](../checks.md). In a condition of your own,
`.is_valid_date(format=)` checks the same thing, as
[conditions](../conditions.md#calendar-dates) explains.

## Failing rows

The failing rows are the rows whose value is not a date written in the
format:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(written).to_pylist():
    print(row)
```

```text
{'order_date': '31/09/2026'}
{'order_date': ' 01/09/2026'}
{'order_date': '2026-09-01'}
```
