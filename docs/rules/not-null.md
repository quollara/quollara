# NotNull

`NotNull(column)` checks that a column has a value in every row. A row
fails this check when the column is missing. Use it alongside a rule such
as `InSet` when the value must be both present and allowed.

## Example

Every order needs a customer email:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3, 4],
        "customer_email": ["a@example.org", None, "c@example.org", None],
    },
    name="orders",
)
check = qa.rules.NotNull("customer_email")
suite = qa.Suite("orders", dataset=orders, checks=[check])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

<!-- excerpt -->
```text
Status   Check                                    Observed   Required   Failing
───────────────────────────────────────────────────────────────────────────────
FAILED   not_null:customer_email                       50%       100%         2
         customer_email has no missing values
         2 of 4 rows are missing customer_email
```

Two of the four orders have no email, so the check fails with 50% of rows
passing.

## Missing values

`NotNull` fails a row whose value is missing, as the suite counts it: a row
with no value, and by default one whose value is not a number, a
floating-point NaN, which a price feed may write for an unavailable quote. A
suite with `missing=[]` counts a NaN as a value instead, and one with
`qa.Missing(...)` adds markers of its own, such as `-999` (see
[what counts as missing](../checks.md#what-counts-as-missing)).

```python
prices = [{"price": p} for p in (12.5, None, float("nan"))]
rule = qa.rules.NotNull("price")
print(qa.testing.evaluate(rule, prices).verdicts)
print(qa.testing.evaluate(rule, prices, missing=[]).verdicts)
```

```text
('passes', 'fails', 'fails')
('passes', 'fails', 'passes')
```

Zero, infinities, the text `"NaN"`, and an empty string all count as present,
unless the suite lists them. The CSV reader treats an empty field as missing
(see [files](../sources/files.md#missing-values)).

## Options

`mostly=` tolerates a share of missing values: `NotNull("customer_email",
mostly=0.95)` passes when at least 95% of rows have an email. `where=`
requires the value only in some rows, such as a cancellation reason on
cancelled orders:

```python
from quollara.core import ir

cancellations = qa.sources.InMemory(
    {"status": ["paid", "cancelled"], "cancel_reason": [None, None]}, name="orders"
)
reason = qa.rules.NotNull("cancel_reason", where=ir.col("status").eq("cancelled"))
checked = qa.run(qa.Suite("orders", dataset=cancellations, checks=[reason]), runtime=PolarsRuntime())
print(checked.check(reason).statement)
print(checked.check(reason).failing)
```

```text
For rows where status is 'cancelled', cancel_reason has no missing values
1
```

The options every rule shares, `severity=`, `name=` and `description=`, are
explained in [what every check shares](../checks.md).

## Failing rows

The failing rows are the rows where the column is missing:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(check).to_pylist():
    print(row)
```

```text
{'order_id': 2, 'customer_email': None}
{'order_id': 4, 'customer_email': None}
```

[`Absent`](absent.md) is the opposite rule, for a column that must have no
value, and [`AllOrNone`](all-or-none.md) checks that several columns are all
present or all missing.
