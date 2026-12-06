# `LengthBetween`

`LengthBetween` measures text length in Unicode code points. It compares each
present length with inclusive bounds. Use it to check a label limit when byte
size differs from character count.

## Example

Set an upper bound for a display label.

```python
import quollara as qa

check = qa.rules.LengthBetween("label", high=4)
rows = [{"label": "Café"}, {"label": "Cafés"}, {"label": ""}, {"label": None}]
print(qa.testing.evaluate(check, rows))
```

```text
label has at most 4 characters. Rows missing label are skipped.

row  label    verdict
0    'Café'   passes
1    'Cafés'  fails
2    ''       passes
3    —        skipped: label is missing

The check fails on these rows: 1 of 3 values has more than 4 characters; lengths range from 0 to 5
```

## Failing rows

Use equal bounds for an exact field width.

```python
from quollara.runtimes.polars import PolarsRuntime

source = qa.sources.InMemory({"label": ["Café", "", "Lee", None]})
check = qa.rules.LengthBetween("label", low=4, high=4)
suite = qa.Suite("sample", dataset=source, checks=[check])
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
print(f"Message:  {result.check(check).message}")
print("Failing rows:")
for row in failures.for_check(check).to_pylist():
    print(f"  {row}")
```

```text
Message:  2 of 3 values do not have 4 characters; lengths range from 0 to 4
Failing rows:
  {'label': ''}
  {'label': 'Lee'}
```

## Options and missing values

Provide either bound or both. The outcome message can report observed lengths.
Empty text in memory has length zero by default. A missing value skips. Empty
CSV fields are missing. [File formats](../sources/formats.md) See [Check
options](../checks.md) for severity, missing markers and passing-share
thresholds.
