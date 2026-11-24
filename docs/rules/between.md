# Between

`Between(column, low=, high=)` checks that a column's values lie within
bounds. Either bound may be left out, for a one-sided check, and both are
included unless you say otherwise.

## Example

A quantity is between 1 and 100, and an amount is greater than 0:

```python
from decimal import Decimal

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {
        "quantity": [5, 2, 250, None],
        "amount": [Decimal("10.00"), Decimal("0.00"), Decimal("7.50"), Decimal("3.00")],
    },
    name="orders",
)
quantity = qa.rules.Between("quantity", 1, 100)
amount = qa.rules.Between("amount", low=0, include_low=False)
suite = qa.Suite("orders", dataset=orders, checks=[quantity, amount])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

<!-- excerpt -->
```text
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   between:quantity                                                66.67%       100%         1
         quantity is between 1 and 100. Rows missing quantity are
         skipped.
         1 of 3 values is outside [1, 100]; values range from 2 to
         250
         1 row skipped: quantity is missing
FAILED   between:amount                                                     75%       100%         1
         amount is greater than 0. Rows missing amount are skipped.
         1 of 4 values is not greater than 0; values range from 0.00
         to 10.00
```

The third quantity, 250, is out of range, and the report says what range the
values take. The second amount is 0, which `include_low=False` leaves out.

## Bounds

`low` and `high` are included by default. `include_low=False` or
`include_high=False` leaves an end out, so a range of days can include its
first day and exclude its last:

```python
from datetime import date

year = qa.rules.Between("day", date(2025, 1, 1), date(2026, 1, 1), include_high=False)
print(year.describe())
```

```text
day is at least 2025-01-01 and less than 2026-01-01. Rows missing day are skipped.
```

Values are compared as they are stored, with no tolerance. A bound is read as
a value of the column's type, so `1` means the decimal `1` for a decimal
column, and a bound that type cannot hold exactly is an `ERROR`, as
[numbers in checks](../checks.md#numbers-in-checks) explains. A range that
holds no value, such as a low bound above the high one, is refused when the
rule is made.

A column read as text cannot be compared with numbers: the check is an `ERROR`
that names the column and its type. Declare the column's type, such as
`schema={"quantity": pa.int64()}` for a [file](../sources/files.md).

## Missing values

A row where the column is missing is skipped, and reported. The share that
passed covers only the values present, so in the example the quantity check
judged three values. To require a value, add [`NotNull`](not-null.md).

## Options

`mostly=` tolerates a share of values out of range, and `where=` limits the
check to some rows. The options every rule shares are explained in
[what every check shares](../checks.md).

## Failing rows

The failing rows are the rows whose value is out of range:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(quantity).to_pylist():
    print(row)
```

```text
{'quantity': 250, 'amount': Decimal('7.50')}
```

To compare one column with another, such as a shipping date after the order
date, use [`ColumnsAscending`](columns-ascending.md).
