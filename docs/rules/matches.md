# Matches

`Matches(column, pattern)` checks that a text column's values match a regular
expression. What counts as valid is yours to define, so Quollara ships no
patterns of its own.

## Example

A SKU is three capital letters, a hyphen and four digits:

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

products = qa.sources.InMemory(
    {"sku": ["ABC-1234", "abc-1234", "ABC-12345", None]},
    name="products",
)
sku = qa.rules.Matches(
    "sku", "^[A-Z]{3}-[0-9]{4}$", description="sku is a catalog code"
)
suite = qa.Suite("products", dataset=products, checks=[sku])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

```text
products: FAILED

Summary
  Checks            0 passed, 0 warned, 1 failed, 0 errors (1 check)
  Rows read         4
  Suite version     4f5cfd33eba6

Data
  Dataset           products
  Source            in-memory dict
  Source kind       in memory
  Data as of        2026-11-24T20:03:13+00:00
  Fingerprint       unavailable
  Consistency       shared memory
  Missing           no value, or not a number

Checks
Status   Check                           Observed   Required   Failing
──────────────────────────────────────────────────────────────────────
FAILED   matches:sku                       33.33%       100%         2
         sku is a catalog code
         2 of 3 values do not match
         1 row skipped: sku is missing

Run
  Run ID            edd22116-7b79-4f4c-9ac5-f7e779c337b0
  Started at        2026-11-24T20:03:13+00:00
  Duration          0 s
  Runtime           polars
  Quollara version  0.1.0
```

The second SKU is in lower case, and the third has five digits. The report
shows the description given in place of the pattern, which is easier to read.

## Patterns

A pattern searches anywhere in the value, so anchor it with `^` and `$` to
match the whole value; without them, `ABC-12345` would match, since it
contains `ABC-1234`. Patterns use a subset of the syntax that every engine
interprets the same way. Write explicit sets such as `[0-9]` and cases such as
`[Ww]omen`, since classes such as `\d` and the case-insensitive flag are
refused; [patterns](../checks.md#patterns) lists what is refused, and why.

A pattern means the same on every runtime. Each engine reads regular
expressions its own way, as in whether `$` matches before a final newline or
`.` matches `\r`, so Quollara writes each pattern in the engine's own syntax
with Quollara's meaning. `$` matches only at the very end of the value, so
`ABC-1234` followed by a newline does not match the SKU pattern, although
Python's `re` would accept it. `.` matches any character except a newline,
including a carriage return. SQL Server 2019 and 2022 have no regular
expressions, so there the check is an `ERROR`, and the other checks run.

## Flags

Two inline flags are allowed. `(?m)` makes `^` and `$` match at the start and
end of every line, not only of the whole value, and `(?s)` lets `.` match a
newline too. Here a note passes when one of its lines is a sign-off:

```python
notes = [
    "Refund issued\nApproved: KY",
    "Approved: KY\n",
    "Refund issued\napproved: ky",
    "Refund issued",
]
approved = qa.rules.Matches(
    "note", "(?m)^Approved: [A-Z]{2}$", description="note has a sign-off line"
)
print(qa.testing.evaluate(approved, [{"note": note} for note in notes]).verdicts)
```

```text
('passes', 'passes', 'fails', 'fails')
```

The first two notes pass, since with `(?m)` the sign-off may be any line,
followed by a newline or not. The third is in lower case, and the last has no
sign-off. A flag can also cover part of a pattern, as in
`(?m:^Approved: )[A-Z]{2}`. Snowflake applies its multiline setting to a whole
pattern, so there a pattern whose `^` and `$` differ in multiline mode is an
`ERROR`, as is a pattern that repeats a part more than 255 times on
PostgreSQL. Each says why, and the other checks run.

## Missing values

A row where the column is missing is skipped, and reported. To require a
value, add [`NotNull`](not-null.md).

## Options

`mostly=` tolerates a share of values that do not match, as in
`Matches("sku", SKU, mostly=0.98)`, and `where=` limits the check to some rows.
`description=` says what the pattern means, as in the example. The options
every rule shares are explained in [what every check shares](../checks.md).

## Failing rows

The failing rows are the rows whose value does not match:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(sku).to_pylist():
    print(row)
```

```text
{'sku': 'abc-1234'}
{'sku': 'ABC-12345'}
```

[`NotMatches`](not-matches.md) is the opposite rule, for text that must not
appear. To check that text is a date, use [`DateFormat`](date-format.md),
which also checks that the date exists.
