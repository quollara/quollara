# Absent

`Absent(column)` checks that a column has no value. It is the opposite of
[`NotNull`](not-null.md), and is usually given `where=`, for a value that
must be missing in some rows, such as a cancellation reason on an order that
was not cancelled.

## Example

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime
from quollara.core import ir

orders = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3],
        "status": ["paid", "cancelled", "paid"],
        "cancel_reason": [None, "fraud", "fraud"],
    },
    name="orders",
)
check = qa.rules.Absent("cancel_reason", where=ir.col("status").ne("cancelled"))
suite = qa.Suite("orders", dataset=orders, checks=[check])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

<!-- excerpt -->
```text
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   absent:cancel_reason                                               50%       100%         1
         For rows where status is not 'cancelled', cancel_reason is
         missing
         1 of 2 rows has cancel_reason
         applies to 2 of 3 rows
```

The check applies to the two orders that were not cancelled, and order 3 has
a cancellation reason, so it fails. The cancelled order is out of scope, so
its reason is not judged.

## Missing values

`Absent` judges missing values, so it skips no row. A row passes when the
column is missing, and fails when it holds any value, an empty string
included.

Missing is what the suite counts as missing: by default no value, or a
floating-point NaN, so rows with no price or a NaN price pass. Zero,
infinities and text values still fail. A suite with `missing=[]` counts a
NaN as a value (see [what counts as missing](../checks.md#what-counts-as-missing)).

## Options

`where=` limits the check to the rows where the value must be missing, as in
the example; [checks on some of the rows](../some-rows.md) explains it.
`mostly=` tolerates a share of rows with a value. The options every rule
shares are explained in [what every check shares](../checks.md).

## Failing rows

The failing rows are the rows in scope that hold a value:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(check).to_pylist():
    print(row)
```

```text
{'order_id': 3, 'status': 'paid', 'cancel_reason': 'fraud'}
```
