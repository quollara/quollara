# `ColumnsAscending`

`ColumnsAscending` compares present values across columns in declaration order.
The check compares every pair within each row, including across a missing
intermediate value. Use it to find a shipment timestamp earlier than the order.

## Example

Compare order and shipping dates with equality allowed.

```python
import quollara as qa
from datetime import date

check = qa.rules.ColumnsAscending(["ordered", "shipped"])
rows = [{"ordered": date(2026, 1, 2), "shipped": date(2026, 1, 2)}]
print(qa.testing.evaluate(check, rows))
```

```text
ordered ≤ shipped, where both are present. Rows with fewer than two present values are skipped.

row  ordered     shipped     verdict
0    2026-01-02  2026-01-02  passes

The check passes on these rows: 0 of 1 rows are out of order
```

## Failing rows

Require a strict increase through the present milestones.

```python
from quollara.runtimes.polars import PolarsRuntime

source = qa.sources.InMemory({
    "ordered": [2, 2, 1],
    "paid": [None, None, 2],
    "shipped": [1, 2, 3],
})
check = qa.rules.ColumnsAscending(["ordered", "paid", "shipped"], strict=True)
suite = qa.Suite("sample", dataset=source, checks=[check])
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
print(f"Message:  {result.check(check).message}")
print("Failing rows:")
for row in failures.for_check(check).to_pylist():
    print(f"  {row}")
```

```text
Message:  2 of 3 rows are out of order
Failing rows:
  {'ordered': 2, 'paid': None, 'shipped': 1}
  {'ordered': 2, 'paid': None, 'shipped': 2}
```

## Options and missing values

Supply two or more distinct compatible columns. With fewer than two present
values the row skips. Each row can fail only once. Add `NotNull` to make an
individual milestone mandatory. See [Check options](../checks.md) for severity,
missing markers and passing-share thresholds.
