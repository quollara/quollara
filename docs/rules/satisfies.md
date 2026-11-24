# Satisfies

`Satisfies(condition)` checks that every row satisfies a condition of your
own. Use it for what no other rule says. [Conditions](../conditions.md)
explains how to build one, across columns, inside nested values, and with
dates and arithmetic.

## Example

A paid order has a positive amount, and its discount is never more than its
amount:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime
from quollara.core import ir

orders = qa.sources.InMemory(
    {
        "status": ["paid", "paid", "new", "paid"],
        "amount": [40.0, 0.0, 0.0, 25.0],
        "discount": [5.0, 0.0, 0.0, 30.0],
    },
    name="orders",
)
paid = ir.col("status").eq("paid")
positive = qa.rules.Satisfies(ir.col("amount").gt(0), where=paid, name="paid_amount")
discounted = qa.rules.Satisfies(ir.col("discount").le(ir.col("amount")), name="discount")
suite = qa.Suite("orders", dataset=orders, checks=[positive, discounted])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

<!-- excerpt -->
```text
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   paid_amount                                                     66.67%       100%         1
         For rows where status is 'paid', amount > 0. Rows are
         skipped if a missing value leaves the condition undecided.
         1 of 3 rows does not satisfy it
         applies to 3 of 4 rows
FAILED   discount                                                           75%       100%         1
         discount ≤ amount. Rows are skipped if a missing value
         leaves the condition undecided.
         1 of 4 rows does not satisfy it
```

The second order is paid with an amount of 0, and the fourth has a discount
larger than its amount. The new order with an amount of 0 is out of scope for
the first check.

## Words

Each condition describes itself in words, which the report shows as the
check's sentence, so you can confirm it says what you meant.
[Conditions in words](../conditions.md#conditions-in-words) shows how
negations, counts and list conditions read. A condition without words shows
as code; give such a check a `description=`.

## Missing values

A row where the condition cannot be decided, because a value it needs is
missing, is skipped, and reported with the columns that were missing. To
require a value, add [`NotNull`](not-null.md).

## Options

Every `Satisfies` check is named `satisfies:` and the columns it reads, so
give each check `name=`, as in the example, to tell them apart. `mostly=`
tolerates a share of rows that do not satisfy the condition, and `where=`
limits the check to some rows. The options every rule shares are explained in
[what every check shares](../checks.md).

## Failing rows

The failing rows are the rows that do not satisfy the condition:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(discounted).to_pylist():
    print(row)
```

```text
{'status': 'paid', 'amount': 25.0, 'discount': 30.0}
```

Before writing a condition, look through [the built-in rules](README.md): a
rule says its promise in fewer words, and its report explains a failure in its
own terms.
