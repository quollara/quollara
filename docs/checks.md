# What every check shares

Every built-in rule takes the same options. Each [rule's page](rules/README.md)
explains how that rule judges a row, including what happens to missing values.

The examples on this page check this table:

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
        qa.Suite("orders", dataset=orders, checks=list(checks)), runtime=PolarsRuntime()
    )
```

## Tolerance

By default a check passes only when every row it judges passes. With
`mostly=`, it passes when at least that share of the rows pass. Here one of
the three quantities is out of range, so the check passes with `mostly=0.6`
and fails with `mostly=0.9`:

```python
loose = qa.rules.Between("quantity", 1, 100, mostly=0.6, name="loose")
strict = qa.rules.Between("quantity", 1, 100, mostly=0.9, name="strict")
for check in checked(loose, strict).checks:
    print(f"{check.check_id}: {check.status.value}, {check.observed:.0%} passed")
```

```text
loose: passed, 67% passed
strict: failed, 67% passed
```

## Severity

A check that fails is `FAILED`, and makes the run fail. Give it
`severity=qa.Severity.WARN` when a violation should be noticed but should not
fail the run: the check is then `WARNED`, and the run still passes.

```python
warned = checked(qa.rules.Between("quantity", 1, 100, severity=qa.Severity.WARN))
print(warned.checks[0].status.value, warned.passed)
```

```text
warned True
```

## Names and descriptions

Each check gets an ID from its rule and column, such as `between:quantity`.
Two checks of the same rule on the same column would share an ID, so give one
of them a name with `name=`, as the tolerance example above does. The ID names
the question a check asks; results, reports and records use it.

Call `describe()` to read the generated statement before running a check.
It includes the check's `where=` condition and, for built-in rules, says how
the check treats missing values. The preview and run record use the same
statement. To put a long pattern into your own words, give a `description=`.
Reports then show your description, and the record keeps both.

```python
sku_check = qa.rules.Matches(
    "sku", "^[A-Z]{2}-[0-9]+$", description="sku is a catalog code"
)
print(sku_check.describe())     # the sentence the check generates
print(sku_check.description)    # the words reports show instead
```

```text
sku matches '^[A-Z]{2}-[0-9]+$'. Rows missing sku are skipped.
sku is a catalog code
```

Neither the name nor the description changes what a check computes, so
neither changes its version (see [comparing runs](records.md#compare-runs-under-the-same-rule)).

## Some of the rows

Every rule takes `where=`, a condition that limits it to the rows it selects.
[Checks on some of the rows](some-rows.md) explains it, with a run that checks
only one day of a growing table.

## Missing values

A rule skips the rows where a value it needs is missing. Those rows neither
pass nor fail, and the share that passed covers only the other rows. Every
report says how many rows a check skipped, and which column was missing. Here
the fourth quantity is missing, so the check judges three rows:

```python
check = checked(qa.rules.Between("quantity", 1, 100)).checks[0]
print(check.applies_to, check.passing, check.failing, check.skipped)
```

```text
4 2 1 1
```

To require a value, add `NotNull`, the rule whose promise is that the value is
there. `Absent` and `AllOrNone` judge missing values too, so these three rules
skip nothing.

### What counts as missing

A value is missing when there is none, or when it is not a number: a
floating-point NaN, which data often holds where a number is not known. Every
check of a suite agrees about a row, and a report only ever says "missing".
Its Data section says once what counted, such as `Missing  no value, or not a
number`.

A suite's `missing=` says what counts, for every check. In data where a NaN
is a real result, such as a calculation's, `missing=[]` makes it a value, and
a report then names it in words: "it is not a number". A team that writes its
own markers for an unknown value, such as `-999` for a price or `"N/A"` for a
status, lists them with `qa.Missing`:

```python
prices = qa.sources.InMemory(
    {"price": [101.25, float("nan"), None, -999.0], "status": ["new", "N/A", "", None]},
    name="prices",
)
result = qa.run(
    qa.Suite(
        "prices",
        dataset=prices,
        missing=qa.Missing([qa.NAN], price=[qa.NAN, -999], status=["N/A"]),
        checks=[qa.rules.NotNull("price"), qa.rules.NotNull("status")],
    ), runtime=PolarsRuntime()
)
for check in result.checks:
    print(check.message)
print(qa.report.to_text(result).split("Data\n")[1].split("\n\n")[0])
```

```text
3 of 4 rows are missing price
2 of 4 rows are missing status
  Dataset           prices
  Source            in-memory dict
  Source kind       in memory
  Data as of        2026-11-21T20:49:16+00:00
  Fingerprint       unavailable
  Consistency       shared memory
  Missing           no value, or not a number
  Missing price     no value, not a number, or -999
  Missing status    no value, or 'N/A'
```

The first list holds kinds of value, which count as missing in every column
of their type: `qa.NAN`, not a number, in number columns, which is the
default, and `qa.EMPTY`, text with no characters, in text columns, which is
not. A value such as `-999` could be real data in another column, so it is
listed only for the columns it means missing in, and a column's own list
replaces the first for that column. Here the empty status counts as a value,
since `qa.EMPTY` is not listed. A marker must be a value of its column's type:
`-999` for a text column makes that column's checks an `ERROR` that says so,
and the other checks run. In a column read from text, such as a CSV's
declared number, a text marker such as `"N/A"` is compared with the text, so
it is missing rather than invalid. Failing rows keep the source's values, so
a row that fails `NotNull("price")` because its price is `-999` shows the
`-999` to fix.

What counts as missing in a column is part of the definition of every check
that reads it, so changing it gives those checks a new version, and leaves
the others as they are. A check reads the columns of its `where=` too: a
marker there changes which rows the check applies to.

## Numbers in checks

A number in a check is read as a value of the column's number type: `5.0`
means `5` for an integer column, and `0.01` means decimal `0.01` for a decimal
column. A number that the column's type cannot hold exactly is an `ERROR`,
never a rounded comparison. Two columns or expressions of different number
types cannot be compared; declare one type for both, for example with
`schema=` on a file.

Comparisons use the stored values, with no tolerance. Integers and decimals
are exact. Floats follow the usual floating-point arithmetic, so a sum of
floats can differ from a stored total by a rounding error; `SumEquals` and
`.near()` allow for that, as [conditions](conditions.md#numbers) explains.

## Patterns

`Matches`, `NotMatches` and the `.matches()` condition take a regular
expression. They use a subset of the syntax that every engine interprets the
same way, so a pattern means the same on every runtime. A pattern searches
anywhere in the value, so anchor it with `^` and `$` to match the whole value.

The parts that engines interpret differently are refused, with a message that
says why. These are `\d`, `\w`, `\s` and their uppercase forms, word
boundaries, named characters, octal escapes, inline comments, `{,3}`, the
case-insensitive and verbose flags, and inside a set, a `[` and the pairs
`&&`, `--`, `~~` and `||`. Write explicit sets such as `[0-9]`, cases such as
`[Ww]omen`, `{0,3}` instead of `{,3}`, and `\[` for the character `[` inside a
set. The allowed inline flags are `m` and `s`. To lay out a long pattern, join
Python strings, each with its own comment.

```python
try:
    qa.rules.Matches("sku", r"^\w+$")
except ValueError as error:
    print(error)
```

```text
pattern '^\\w+$' uses \w, which regex engines interpret differently; write the characters you mean, such as [A-Za-z0-9_]
```
