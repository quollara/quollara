# `ColumnsEqual`

`ColumnsEqual` requires the present values in a row to agree. The runtime
compares each pair of present values. Use it when two systems record the same
business fact.

## Example

Compare the billing and shipping countries.

```python
import quollara as qa

check = qa.rules.ColumnsEqual(["billing", "shipping"])
rows = [
    {"billing": "CA", "shipping": "CA"},
    {"billing": "US", "shipping": "CA"},
]
print(qa.testing.evaluate(check, rows))
```

```text
billing = shipping, where both are present. Rows with fewer than two present values are skipped.

row  billing  shipping  verdict
0    'CA'     'CA'      passes
1    'US'     'CA'      fails

The check fails on these rows: 1 of 2 rows has different values
```

## Failing rows

Include an optional third source of the country code.

```python
from quollara.runtimes.polars import PolarsRuntime

source = qa.sources.InMemory({
    "billing": ["CA", "US", "CA"],
    "shipping": ["CA", None, None],
    "account": [None, "CA", None],
})
check = qa.rules.ColumnsEqual(["billing", "shipping", "account"])
suite = qa.Suite("sample", dataset=source, checks=[check])
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
print(f"Message:  {result.check(check).message}")
print("Failing rows:")
for row in failures.for_check(check).to_pylist():
    print(f"  {row}")
```

```text
Message:  1 of 2 rows has different values
Failing rows:
  {'billing': 'US', 'shipping': None, 'account': 'CA'}
```

## Options and missing values

Fewer than two present values leaves a row skipped. Use compatible types.
Comparisons are exact. Use [Conditions](../conditions/write.md#numbers) for an
explicit numeric tolerance. See [Check options](../checks.md) for severity,
missing markers and passing-share thresholds.
