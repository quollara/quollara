# `NotInSet`

`NotInSet` rejects listed values or complete combinations. After selection it
counts forbidden entries. Use it for known placeholders or sentinel
coordinates.

## Example

Identify placeholder borough codes.

```python
import quollara as qa

check = qa.rules.NotInSet("borough", ["Unknown", "N/A"])
rows = [{"borough": "Queens"}, {"borough": "Unknown"}, {"borough": None}]
print(qa.testing.evaluate(check, rows))
```

```text
borough is none of 'Unknown', 'N/A'. Rows missing borough are skipped.

row  borough    verdict
0    'Queens'   passes
1    'Unknown'  fails
2    —          skipped: borough is missing

The check fails on these rows: 1 of 2 values is forbidden
```

## Failing rows

Forbid the coordinate pair that represents an unlocated store.

```python
from quollara.runtimes.polars import PolarsRuntime

source = qa.sources.InMemory({"lat": [0, 0, None], "lon": [10, 0, 0]})
check = qa.rules.NotInSet(["lat", "lon"], [(0, 0)])
suite = qa.Suite("sample", dataset=source, checks=[check])
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
print(f"Message:  {result.check(check).message}")
print("Failing rows:")
for row in failures.for_check(check).to_pylist():
    print(f"  {row}")
```

```text
Message:  1 of 2 rows has a forbidden combination
Failing rows:
  {'lat': 0, 'lon': 0}
```

## Options and missing values

Match the literal types to the columns. One forbidden pair leaves other points
on the equator eligible. Missing components skip the row. Reordering forbidden
entries preserves the version. Use [`InSet`](in-set.md) for an allowlist. See
[Check options](../checks.md) for severity, missing markers and passing-share
thresholds.
