# Unique

Unique requires each complete key to occur once. The check groups selected keys
and fails every row in a repeated group. Use it to prevent an ambiguous lookup
or an accidental many-to-many join.

## Example

Check zone identifiers before using them as join keys.

```python
import quollara as qa

check = qa.rules.Unique("zone_id")
rows = [{"zone_id": 1}, {"zone_id": 2}, {"zone_id": 2}, {"zone_id": None}]
print(qa.testing.evaluate(check, rows))
```

```text
zone_id is unique. Rows missing zone_id are skipped.

row  zone_id  verdict
0    1        passes
1    2        fails
2    2        fails
3    —        skipped: zone_id is missing

The check fails on these rows: 2 of 3 rows have a duplicate
```

## Failing rows

Test whether borough and zone name together identify a zone.

```python
from quollara.runtimes.polars import PolarsRuntime

source = qa.sources.InMemory({
    "borough": ["Q", "Q", "B", "B"],
    "zone": ["Park", "Park", "Park", None],
})
check = qa.rules.Unique(["borough", "zone"])
suite = qa.Suite("sample", dataset=source, checks=[check])
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
print(f"Message:  {result.check(check).message}")
print("Failing rows:")
for row in failures.for_check(check).to_pylist():
    print(f"  {row}")
```

```text
Message:  2 of 3 rows have a duplicate
Failing rows:
  {'borough': 'Q', 'zone': 'Park'}
  {'borough': 'Q', 'zone': 'Park'}
```

## Options and missing values

A missing key component skips the row. Add `NotNull` for mandatory components.
The sample limit bounds capture only. A check-level selection restricts which
rows can form a duplicate group. [Row selection](../conditions/select-rows.md) See
[Check options](../checks.md) for severity, missing markers and passing-share
thresholds.
