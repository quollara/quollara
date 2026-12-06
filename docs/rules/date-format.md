# `DateFormat`

`DateFormat` checks the spelling and calendar parts of a text value. It judges
the text before a consumer converts it. Use it to identify an impossible day in
a value that looks like a date.

## Example

Check an ISO date using the default format.

```python
import quollara as qa

check = qa.rules.DateFormat("date")
rows = [{"date": "2024-02-29"}, {"date": "2025-02-29"}]
print(qa.testing.evaluate(check, rows))
```

```text
date is a date written YYYY-MM-DD. Rows missing date are skipped.

row  date          verdict
0    '2024-02-29'  passes
1    '2025-02-29'  fails

The check fails on these rows: 1 of 2 values is not dates written YYYY-MM-DD
```

## Failing rows

Check the declared day-first format including whitespace and missing input.

```python
from quollara.runtimes.polars import PolarsRuntime

source = qa.sources.InMemory({
    "date": ["29/02/2024", "31/09/2025", " 01/09/2025", None]
})
check = qa.rules.DateFormat("date", "%d/%m/%Y")
suite = qa.Suite("sample", dataset=source, checks=[check])
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
print(f"Message:  {result.check(check).message}")
print("Failing rows:")
for row in failures.for_check(check).to_pylist():
    print(f"  {row}")
```

```text
Message:  2 of 3 values are not dates written DD/MM/YYYY
Failing rows:
  {'date': '31/09/2025'}
  {'date': ' 01/09/2025'}
```

## Options and missing values

Use %Y for a four-digit year and %m, %d, %H, %M and %S for two-digit fields. %%
is a literal percent. Letters, spaces and `- / . : , _` can separate fields. A
year is required and a day requires a month. A year/month format checks only
those parts. Missing text skips. For a typed date, compare the value directly.
See [Check options](../checks.md) for severity, missing markers and
passing-share thresholds.
