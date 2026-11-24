# LengthBetween

`LengthBetween(column, low=, high=)` checks that a text column's values have a
number of characters within bounds. Both bounds are included, either may be
left out, and equal bounds require that exact length.

## Example

A SKU has exactly 8 characters, and a name between 1 and 20:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

products = qa.sources.InMemory(
    {
        "sku": ["ABC-1234", "AB-1234", "ABC-1234"],
        "name": ["Café chair", "", "Oak table"],
    },
    name="products",
)
sku = qa.rules.LengthBetween("sku", 8, 8)
name = qa.rules.LengthBetween("name", low=1, high=20)
suite = qa.Suite("products", dataset=products, checks=[sku, name])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

<!-- excerpt -->
```text
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   length_between:sku                                              66.67%       100%         1
         sku has exactly 8 characters. Rows missing sku are skipped.
         1 of 3 values does not have 8 characters; lengths range
         from 7 to 8
FAILED   length_between:name                                             66.67%       100%         1
         name has 1 to 20 characters. Rows missing name are skipped.
         1 of 3 values does not have 1 to 20 characters; lengths
         range from 0 to 10
```

The second SKU has 7 characters, and the second name is empty, which is a
value with no characters, not a missing value.

## Characters

A character is a Unicode code point, counted the same way on every runtime, so
`é` counts as one character, not as the two bytes it takes in UTF-8.

## Missing values

A row where the column is missing is skipped, and reported. To require a
value, add [`NotNull`](not-null.md).

## Options

`mostly=` tolerates a share of values of another length, and `where=` limits
the check to some rows. The options every rule shares are explained in
[what every check shares](../checks.md).

## Failing rows

The failing rows are the rows whose value has another length:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(sku).to_pylist():
    print(row)
```

```text
{'sku': 'AB-1234', 'name': ''}
```

To check the characters themselves, use [`Matches`](matches.md).
