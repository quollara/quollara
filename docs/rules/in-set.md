# `InSet`

`InSet` requires a value or complete combination to be in an allowed set. The
check compares the selected present values. Use it for codes that downstream
systems can price or route.

## Example

Check a status against the accepted vocabulary.

```python
import quollara as qa

check = qa.rules.InSet("status", ["new", "paid"])
rows = [{"status": "paid"}, {"status": "lost"}, {"status": None}]
print(qa.testing.evaluate(check, rows))
```

```text
status is one of 'new', 'paid'. Rows missing status are skipped.

row  status  verdict
0    'paid'  passes
1    'lost'  fails
2    —       skipped: status is missing

The check fails on these rows: 1 of 2 values is not in the set
```

## Failing rows

Declare the valid country and currency pairs.

```python
from quollara.runtimes.polars import PolarsRuntime

source = qa.sources.InMemory({
    "country": ["US", "CA", None],
    "currency": ["USD", "USD", "CAD"],
})
check = qa.rules.InSet(["country", "currency"], [("CA", "CAD"), ("US", "USD")])
suite = qa.Suite("sample", dataset=source, checks=[check])
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
print(f"Message:  {result.check(check).message}")
print("Failing rows:")
for row in failures.for_check(check).to_pylist():
    print(f"  {row}")
```

```text
Message:  1 of 2 rows has a combination that is not allowed
Failing rows:
  {'country': 'CA', 'currency': 'USD'}
```

## Options and missing values

Supply a nonempty collection of typed values. A combination needs one component
per column, in declaration order. Omit None from the set and use `NotNull` to
require presence. Incomplete keys skip. Reordering the allowed entries
preserves the check version. See [Check options](../checks.md) for severity,
missing markers and passing-share thresholds.
