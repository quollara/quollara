# NotMatches

`NotMatches(column, pattern)` checks that a text column's values do not match
a regular expression. It suits text that must not appear, such as a test
prefix or a placeholder.

## Example

No coupon in production data is a test coupon:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {"coupon": ["SPRING10", "TEST-1", "WINTER5", None]},
    name="orders",
)
no_test = qa.rules.NotMatches("coupon", "^TEST-")
suite = qa.Suite("orders", dataset=orders, checks=[no_test])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
orders: FAILED

Summary
  Checks            0 passed, 0 warned, 1 failed, 0 errors (1 check)
  Rows read         4
  Suite version     ec7b7af00368

Data
  Dataset           orders
  Source            in-memory dict
  Source kind       in memory
  Data as of        2026-11-24T20:03:14+00:00
  Fingerprint       unavailable
  Consistency       shared memory
  Missing           no value, or not a number

Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   not_matches:coupon                                              66.67%       100%         1
         coupon does not match '^TEST-'. Rows missing coupon are
         skipped.
         1 of 3 values matches '^TEST-'
         1 row skipped: coupon is missing

Run
  Run ID            ddf6ccaa-102b-461e-8b1f-cd905c81cda1
  Started at        2026-11-24T20:03:14+00:00
  Duration          0 s
  Runtime           polars
  Quollara version  0.1.0
```

## Patterns

Patterns are those of [`Matches`](matches.md): they search anywhere in the
value unless anchored with `^` and `$`, and use the portable subset that
[patterns](../checks.md#patterns) describes. Here `^` anchors the prefix, so a
coupon such as `SPRINGTEST-1` passes.

## Missing values

A row where the column is missing is skipped, and reported. To require a
value, add [`NotNull`](not-null.md).

## Options

`mostly=` tolerates a share of values that match, and `where=` limits the
check to some rows. The options every rule shares are explained in
[what every check shares](../checks.md).

## Failing rows

The failing rows are the rows whose value matches:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(no_test).to_pylist():
    print(row)
```

```text
{'coupon': 'TEST-1'}
```

To forbid exact values rather than a pattern, use
[`NotInSet`](not-in-set.md).
