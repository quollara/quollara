# Check options

Every rule takes the same options. They set how a check is named and worded,
what a violation means for the run, how many failing rows you accept, and
the rows it applies to. Agree on them with the data owner: they turn a rule
into the requirement you both mean.

| Option | What it sets | Use it when |
| --- | --- | --- |
| `name` | The check's ID. | Two checks would have the same ID, or you want a name the team knows. |
| `description` | The words reports show for the check. | The generated sentence is correct but not how the team says it. |
| `severity` | What a violation means for the run: `ERROR` fails it, `WARN` warns. | A violation should be reported but not stop a pipeline. |
| `mostly` | The share of rows that must pass. | A few failing rows are acceptable, by agreement. |
| `where` | The rows the check applies to. | The requirement holds only for some rows. See [Row selection](row-selection.md). |

What counts as a missing value is set on the suite, for every check. See
[What counts as missing](#what-counts-as-missing).

## Name and word a check

A check's ID is made from its rule and its columns, such as
`between:quantity`. Give a check a `name` when two checks would have the same
ID, or when the team already has a name for the requirement. Give it a
`description` to choose the words that reports show.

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


sku_check = qa.rules.Matches(
    "sku",
    "^[A-Z]{2}-[0-9]+$",
    name="sku_is_catalog_code",
    description="sku is a catalog code",
)
# The sentence the check generates, then the words reports show instead.
print(f"Check ID:     {sku_check.check_id}")
print(f"Generated:    {sku_check.describe()}")
print(f"Description:  {sku_check.description}")
```

```text
Check ID:     sku_is_catalog_code
Generated:    sku matches '^[A-Z]{2}-[0-9]+$'. Rows missing sku are skipped.
Description:  sku is a catalog code
```

The generated sentence says exactly what the check computes. Review it with
the data owner before the check goes live. The record keeps both the
sentence and the description. A name changes the check's ID, and so the
suite's version; neither option changes the check's version.

## Decide what a violation means

`severity` says what a violated check means for the run. With the default,
`qa.Severity.ERROR`, the check fails and so does the run. With
`qa.Severity.WARN`, the check is `warned` and the run still passes.

```python
warned = checked(
    qa.rules.Between("quantity", 1, 100, severity=qa.Severity.WARN)
)
print(f"Check status:  {warned.checks[0].status.value}")
print(f"Run status:    {warned.status.value}")
print(f"Run passed:    {warned.passed}")
warned.raise_for_failures()
print("raise_for_failures() did not raise")
```

```text
Check status:  warned
Run status:    warned
Run passed:    True
raise_for_failures() did not raise
```

`qa.run` does not raise when a check fails: severity decides only the
status. A pipeline
stops when it calls `raise_for_failures()`, which raises for a failed run and
not for a warned one. So use severity to choose which violations stop the
pipeline:

- `ERROR` for what breaks the people who use the data, such as a missing
  key or a negative price.
- `WARN` for what the team should see but not block on: a new check that you
  are still trying out, a soft expectation, or a known issue that you are
  already resolving with the producer.

A warned check is in the report and the record like any other, so you can
count warnings over time and decide when to make a check an error.

If you know Databricks DQX: its `criticality` also chooses between `error`
and `warn`, and it also splits the rows, so that failing rows go to a
quarantine table. Quollara does not split or change your data. It decides
each check over the rows, and keeps the failing rows as evidence when you
ask for them with `qa.FailingRows`. What to do with those rows is up to your
pipeline.

## Accept some failing rows

A row check judges each row it applies to. A row passes or fails, or it is
skipped because a value the rule needs is missing.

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

By default every row that is judged must pass. When the team accepts a few
exceptions, such as "99% of postcodes are valid", set `mostly` to the share
of rows that must pass.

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

The share is passing / (passing + failing + invalid): skipped rows and rows
outside `where=` do not count. A check with no rows to judge passes. A check
that passes with `mostly` still finds its failing rows, so you can see the
exceptions you accepted.

## What counts as missing

No value always counts as missing, and by default so does a floating-point
NaN. Producers often write a missing value another way, such as `-999` or
`"N/A"`. Declare those markers on the suite with `missing=`, for every column
or for one column.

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
  Data as of        2026-12-06T22:33:52+00:00
  Fingerprint       unavailable
  Consistency       shared memory
  Missing           no value, or not a number
  Missing price     no value, not a number, or -999
  Missing status    no value, or 'N/A'
```

A missing value is missing for every check: `NotNull` fails on it, and other
rules skip the row. A list for one column replaces the suite's list for that
column. Use `missing=[]` to count NaN as a value, and `qa.EMPTY` to count
empty text as missing. In a CSV column with a declared type, a text marker
applies before the value is converted. Changing the markers a check reads
changes the check's version. See [Conditions](conditions.md#numbers) for
numbers.
