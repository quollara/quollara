# Matches

`Matches(column, pattern)` checks that a text column's values match a regular
expression. What counts as valid is yours to define, so Quollara ships no
patterns of its own.

## Example

A SKU is three capital letters, a hyphen and four digits:

```python
import quollara as qa

products = qa.sources.InMemory(
    {"sku": ["ABC-1234", "abc-1234", "ABC-12345", None]},
    name="products",
)
sku = qa.rules.Matches("sku", "^[A-Z]{3}-[0-9]{4}$", description="sku is a catalog code")
suite = qa.Suite("products", dataset=products, checks=[sku])
qa.report.show(qa.run(suite))
```

<!-- excerpt -->
```text
Status   Check                           Observed   Required   Failing
──────────────────────────────────────────────────────────────────────
FAILED   matches:sku                       33.33%       100%         2
         sku is a catalog code
         2 of 3 values do not match
         1 row skipped: sku is missing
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
with Quollara's meaning. SQL Server 2019 and 2022 have no regular
expressions, so there the check is an `ERROR`, and the other checks run.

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
qa.run(suite, failing_rows=failures)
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
