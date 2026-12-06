# `NotMatches`

`NotMatches` requires a pattern to be absent from present text. It counts
selected values containing a match as failures. Use it to keep test coupons out
of a production promotion.

## Example

Anchor a forbidden prefix.

```python
import quollara as qa

check = qa.rules.NotMatches("coupon", "^TEST")
rows = [{"coupon": "TEST5"}, {"coupon": "LATEST5"}, {"coupon": None}]
print(qa.testing.evaluate(check, rows))
```

```text
coupon does not match '^TEST'. Rows missing coupon are skipped.

row  coupon     verdict
0    'TEST5'    fails
1    'LATEST5'  passes
2    —          skipped: coupon is missing

The check fails on these rows: 1 of 2 values matches '^TEST'
```

## Failing rows

Search the whole value when an internal occurrence also disqualifies a coupon.

```python
from quollara.runtimes.polars import PolarsRuntime

source = qa.sources.InMemory({"coupon": ["TEST5", "LATEST5", "SAVE5"]})
check = qa.rules.NotMatches("coupon", "TEST", mostly=0.5)
suite = qa.Suite("sample", dataset=source, checks=[check])
failures = qa.FailingRows(limit=3)
result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
print(f"Message:  {result.check(check).message}")
print("Failing rows:")
for row in failures.for_check(check).to_pylist():
    print(f"  {row}")
```

```text
Message:  2 of 3 values match 'TEST'
Failing rows:
  {'coupon': 'TEST5'}
  {'coupon': 'LATEST5'}
```

## Options and missing values

Missing values skip. A passing threshold can leave individual failures
available in capture. Use `NotInSet` for exact forbidden values. [Pattern
syntax](../conditions/write.md#patterns) See [Check options](../checks.md) for
severity, missing markers and passing-share thresholds.
