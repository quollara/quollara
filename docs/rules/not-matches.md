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

<!-- excerpt -->
```text
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   not_matches:coupon                                              66.67%       100%         1
         coupon does not match '^TEST-'. Rows missing coupon are
         skipped.
         1 of 3 values matches '^TEST-'
         1 row skipped: coupon is missing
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
