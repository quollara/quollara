# InSet

`InSet(column, values)` checks that a column's values are among the allowed
ones. Over several columns, it checks that each row's combination of values is
an allowed combination.

## Example

A status is one the business knows, and a country is billed in its own
currency:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {
        "status": ["new", "paid", "lost", "paid"],
        "country": ["CA", "US", "CA", "US"],
        "currency": ["CAD", "USD", "USD", "USD"],
    },
    name="orders",
)
known_status = qa.rules.InSet("status", ["new", "paid", "shipped"])
billing = qa.rules.InSet(["country", "currency"], [("CA", "CAD"), ("US", "USD")])
suite = qa.Suite("orders", dataset=orders, checks=[known_status, billing])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

<!-- excerpt -->
```text
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   in_set:status                                                      75%       100%         1
         status is one of 'new', 'paid', 'shipped'. Rows missing
         status are skipped.
         1 of 4 values is not in the set
FAILED   in_set:country,currency                                            75%       100%         1
         (country, currency) is one of ('CA', 'CAD'), ('US', 'USD').
         Rows missing any of these values are skipped.
         1 of 4 rows is not allowed combinations
```

`lost` is not an allowed status, and the third order bills Canada in US
dollars. Two single-column checks would pass that row, since `CA` and `USD`
are each allowed on their own; only the combination is wrong.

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
for row in failures.for_check(billing).to_pylist():
    print(row)
```

```text
{'status': 'lost', 'country': 'CA', 'currency': 'USD'}
```

[`NotInSet`](not-in-set.md) is the opposite rule, for values that are
forbidden.
