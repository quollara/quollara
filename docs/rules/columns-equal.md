# ColumnsEqual

`ColumnsEqual(columns)` checks that, in each row, the columns hold the same
value. It suits values that must agree, such as a billing and a shipping
country.

## Example

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3],
        "billing_country": ["CA", "US", "CA"],
        "shipping_country": ["CA", "CA", None],
    },
    name="orders",
)
same_country = qa.rules.ColumnsEqual(["billing_country", "shipping_country"])
suite = qa.Suite("orders", dataset=orders, checks=[same_country])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
orders: FAILED

Summary
  Checks            0 passed, 0 warned, 1 failed, 0 errors (1 check)
  Rows read         3
  Suite version     a3c84a104b3d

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
FAILED   columns_equal:billing_country,shipping_country                     50%       100%         1
         billing_country = shipping_country, where both are present.
         Rows with fewer than two present values are skipped.
         1 of 2 rows has different values
         1 row skipped: shipping_country is missing

Run
  Run ID            8b3ff382-ea5c-406c-8d99-ca718028f1cf
  Started at        2026-11-24T20:03:13+00:00
  Duration          0 s
  Runtime           polars
  Quollara version  0.1.0
```

Order 2 is billed to the United States and shipped to Canada. Order 3 has no
shipping country, so there is nothing to compare, and the check skips it.

## Comparing values

Every pair of present values is compared, so with three columns, two values
that agree pass even when the third is missing. Values are compared as they
are stored, with no tolerance, and the columns' types must compare with each
other.

## Missing values

A row with fewer than two values present is skipped, and reported. To require
the values, add [`NotNull`](not-null.md) for each column.

## Options

`mostly=` tolerates a share of rows that disagree, and `where=` limits the
check to some rows. The options every rule shares are explained in
[what every check shares](../checks.md).

## Failing rows

The failing rows are the rows whose values disagree:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(same_country).to_pylist():
    print(row)
```

```text
{'order_id': 2, 'billing_country': 'US', 'shipping_country': 'CA'}
```

To check that a column is the sum of others, use [`SumEquals`](sum-equals.md).
