# Matches

Matches searches present text for a portable regular expression. The runtime
translates the pattern and counts values without a match. Use anchors to
validate the shape of a product identifier.

## Example

Anchor a product code to the start and end of the value.

```python
import quollara as qa

check = qa.rules.Matches("sku", "^[A-Z]{2}-[0-9]+$")
rows = [{"sku": "AB-19"}, {"sku": "Ab-19"}, {"sku": None}]
print(qa.testing.evaluate(check, rows))
```

```text
sku matches '^[A-Z]{2}-[0-9]+$'. Rows missing sku are skipped.

row  sku      verdict
0    'AB-19'  passes
1    'Ab-19'  fails
2    —        skipped: sku is missing

The check fails on these rows: 1 of 2 values does not match
```

## Failing rows

Use multiline mode when a sign-off may appear on a line inside a longer value.

```python
from quollara.runtimes.polars import PolarsRuntime

source = qa.sources.InMemory({
    "note": ["received\napproved", "unapproved", None]
})
check = qa.rules.Matches("note", "(?m)^approved$")
suite = qa.Suite("sample", dataset=source, checks=[check])
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
print(f"Message:  {result.check(check).message}")
print("Failing rows:")
for row in failures.for_check(check).to_pylist():
    print(f"  {row}")
```

```text
Message:  1 of 2 values does not match
Failing rows:
  {'note': 'unapproved'}
```

## Options and missing values

Without anchors the pattern can match a substring. Multiline mode changes line
anchors and dot-all mode lets a dot match a newline. Missing text skips. Supply
a description for a long expression. An unsupported engine feature returns
ERROR. [Pattern syntax](../conditions/write.md#patterns) See [Check
options](../checks.md) for severity, missing markers and passing-share
thresholds.
