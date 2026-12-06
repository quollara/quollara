# Check options

Check options set the required passing share, severity, identity, wording and
row selection. The suite declares these before the runtime computes the checks.
Use them to agree with the data owner on how many exceptions are tolerable and
whether a violation should stop a job.

## Strict requirements

Run the check at its default threshold.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3, 4],
        "quantity": [5, 2, 250, None],
        "sku": ["AB-1", "AB-2", "x", "AB-4"],
    },
    name="orders",
)


def checked(*checks):
    """Runs the checks on the orders, and returns the result."""
    return qa.run(
        qa.Suite("orders", dataset=orders, checks=list(checks)),
        runtime=PolarsRuntime(),
    )
```

```python
check = checked(qa.rules.Between("quantity", 1, 100)).checks[0]
print(f"Applies to:  {check.applies_to} rows")
print(f"Passing:     {check.passing}")
print(f"Failing:     {check.failing}")
print(f"Skipped:     {check.skipped}")
```

```text
Applies to:  4 rows
Passing:     2
Failing:     1
Skipped:     1
```

## Passing-share threshold

Set `mostly` to the minimum passing share the team requires.

```python
loose = qa.rules.Between("quantity", 1, 100, mostly=0.6, name="loose")
strict = qa.rules.Between("quantity", 1, 100, mostly=0.9, name="strict")
for check in checked(loose, strict).checks:
    print(check.check_id)
    print(f"  Status:         {check.status.value}")
    print(f"  Passing share:  {check.observed:.0%} of the rows not skipped")
```

```text
loose
  Status:         passed
  Passing share:  67% of the rows not skipped
strict
  Status:         failed
  Passing share:  67% of the rows not skipped
```

For built-in row checks the share is passing / (passing + failing + invalid).
Excluded and skipped rows contribute nothing. With no denominator the check
passes without an observed share or required bound. A check can pass while
still identifying failing rows.

## Severity

Set warning severity for a violation that the job may continue past.

```python
warned = checked(
    qa.rules.Between("quantity", 1, 100, severity=qa.Severity.WARN)
)
print(f"Check status:  {warned.checks[0].status.value}")
print(f"Run passed:    {warned.passed}")
```

```text
Check status:  warned
Run passed:    True
```

A warning-severity violation gives the check WARNED. If this is the worst
outcome, the run also has status WARNED and `passed=True`. A run warning in
`result.warnings` describes an operational or input issue and has no effect on
status.

## Names and descriptions

Name checks that would otherwise have the same ID and review their wording.

```python
sku_check = qa.rules.Matches(
    "sku",
    "^[A-Z]{2}-[0-9]+$",
    description="sku is a catalog code",
)
# The sentence the check generates, then the words reports show instead.
print(f"Generated:    {sku_check.describe()}")
print(f"Description:  {sku_check.description}")
```

```text
Generated:    sku matches '^[A-Z]{2}-[0-9]+$'. Rows missing sku are skipped.
Description:  sku is a catalog code
```

Use `describe()` for the generated statement. A supplied description controls
the display wording. The record keeps both. A name changes the ID and can
change the suite version. Neither option changes the check version. A check's
own `where=`, severity and passing-share threshold enter its definition. [Row
selection](row-selection.md) explains how `where=` selects rows.

## What counts as missing

Declare missing markers for the suite or for a particular column.

```python
prices = qa.sources.InMemory(
    {
        "price": [101.25, float("nan"), None, -999.0],
        "status": ["new", "N/A", "", None],
    },
    name="prices",
)
result = qa.run(
    qa.Suite(
        "prices",
        dataset=prices,
        missing=qa.Missing([qa.NAN], price=[qa.NAN, -999], status=["N/A"]),
        checks=[qa.rules.NotNull("price"), qa.rules.NotNull("status")],
    ),
    runtime=PolarsRuntime(),
)
for check in result.checks:
    print(check.check_id)
    print(f"  Message:  {check.message}")
data = qa.report.to_text(result).split("Data\n")[1].split("\n\n")[0]
print("The report's Data section:")
print(data)
```

```text
not_null:price
  Message:  3 of 4 rows are missing price
not_null:status
  Message:  2 of 4 rows are missing status
The report's Data section:
  Dataset           prices
  Source            in-memory dict
  Source kind       in memory
  Data as of        2026-12-06T22:21:31+00:00
  Fingerprint       unavailable
  Consistency       shared memory
  Missing           no value, or not a number
  Missing price     no value, not a number, or -999
  Missing status    no value, or 'N/A'
```

No value always counts as missing. By default floating-point NaN also counts.
Use `missing=[]` to keep NaN present. A column-specific list replaces the
suite's default list for that column. Use `qa.EMPTY` to treat empty text as
missing. In a declared CSV column, a text marker applies before conversion.
Capture can retain the original marker. Changing relevant markers changes the
version of a check that reads the column, including in its selection. See
[Conditions](conditions.md#numbers) for numbers and
[Patterns](conditions.md#patterns) for pattern syntax.
