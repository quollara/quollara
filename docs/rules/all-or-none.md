# AllOrNone

`AllOrNone(columns)` checks that, in each row, the columns are all present or
all missing. It suits values that only make sense together, such as a
promotion's start and end, or the parts of an address.

## Example

```python
from datetime import date

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3],
        "promo_start": [date(2026, 11, 1), None, date(2026, 11, 1)],
        "promo_end": [date(2026, 11, 30), None, None],
    },
    name="orders",
)
both_or_neither = qa.rules.AllOrNone(["promo_start", "promo_end"])
suite = qa.Suite("orders", dataset=orders, checks=[both_or_neither])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

<!-- excerpt -->
```text
Status   Check                                                      Observed   Required   Failing
─────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   all_or_none:promo_start,promo_end                            66.67%       100%         1
         promo_start and promo_end are all present or all missing
         1 of 3 rows has some of the columns, not all
```

Order 1 has a whole promotion and order 2 none, so both pass. Order 3 has a
start without an end, so it fails.

## Missing values

`AllOrNone` judges missing values, so it skips no row. To require the values,
use [`NotNull`](not-null.md) for each column; to require them missing, use
[`Absent`](absent.md).

## Options

`mostly=` tolerates a share of rows with some values but not all, and
`where=` limits the check to some rows. The options every rule shares are
explained in [what every check shares](../checks.md).

## Failing rows

The failing rows are the rows with some of the values but not all:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(both_or_neither).to_pylist():
    print(row)
```

```text
{'order_id': 3, 'promo_start': datetime.date(2026, 11, 1), 'promo_end': None}
```
