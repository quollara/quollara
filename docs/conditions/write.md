# Write conditions

A condition is a statement about the values in one row, such as "the order
shipped on or after the day it was created". You write it with
[`ir`](README.md), `ir.col` and its methods, and use it in two places: as a
requirement, with `qa.rules.Satisfies`, and to choose the rows a check
applies to, with `where=`.

The built-in rules cover the common requirements. A condition covers the
rest, such as a requirement across columns, without changing the source.
Quollara writes each condition out in words, so the data owner can confirm
that the check means what they asked for. The runtime checks the column types
of a condition when it reads the data.

## Across columns

Compare fields with an expression method.

```python
from datetime import date

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime
from quollara.core import ir

shipments = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3],
        "created_at": [
            date(2026, 10, 1),
            date(2026, 10, 2),
            date(2026, 10, 3),
        ],
        "shipped_at": [date(2026, 10, 2), date(2026, 10, 1), None],
    },
    name="shipments",
)
shipped_after = qa.rules.Satisfies(
    ir.col("shipped_at").ge(ir.col("created_at"))
)
shipped = qa.run(
    qa.Suite("shipments", dataset=shipments, checks=[shipped_after]),
    runtime=PolarsRuntime(),
)
check = shipped.check(shipped_after)
print(f"Statement:  {check.statement}")
print(f"Failing:    {check.failing}")
print(f"Skipped:    {check.skipped}")
```

```text
Statement:  shipped_at ≥ created_at. Rows are skipped if a missing value leaves the condition undecided.
Failing:    1
Skipped:    1
```

Use `.eq()`, `.ne()`, `.lt()`, `.le()`, `.gt()` and `.ge()`. Python's `==`
compares the expression objects and returns a Boolean. Satisfies requires a
condition. Combine conditions with `&` and `|`, and negate with `~`.

## Conditions in words

Preview the requirement with the data owner.

```python
for condition in [
    ~ir.col("sku").matches("^X"),
    ir.col("subtotal").le(ir.col("total")),
]:
    print(f"Statement:  {qa.rules.Satisfies(condition).describe()}")
```

```text
Statement:  sku does not match '^X'. Rows are skipped if a missing value leaves the condition undecided.
Statement:  subtotal ≤ total. Rows are skipped if a missing value leaves the condition undecided.
```

A condition can fall back to code when it has no wording. Give the check a
description for readers. Use `ir.count_true(a, b)` to count true conditions
within one row. A missing decision contributes zero. Use
`ir.count_where(condition)` to count rows.

## Nested fields and lists

Select fields by name and list items by position.

```python
email = ir.col("customer").field("contact").field("email")
items = ir.col("order").field("items")
quantity = items.list_get(0).field("quantity")

checks = [
    qa.rules.Satisfies(email.is_not_null(), name="contact_email"),
    qa.rules.Satisfies(items.list_len().gt(0), name="has_items"),
    qa.rules.Satisfies(quantity.gt(0), name="first_quantity"),
]
```

A dotted column name is literal. Use `.field()` to enter a struct. A missing
parent or an out-of-range list index gives a missing value. An unknown or
ambiguous field name produces a type error. `list_len()` counts all items,
including missing ones. An empty list has length zero.

## Every item or any item

Apply a condition to each item without expanding the input rows.

```python
all_positive = items.list_all(lambda item: item.field("quantity").gt(0))
any_positive = items.list_any(lambda item: item.field("quantity").gt(0))
strict = items.list_all(
    lambda item: (
        item.field("quantity").is_not_null() & item.field("quantity").gt(0)
    )
)
# Conditions nest, and can refer to the enclosing item.
groups_valid = ir.col("groups").list_all(
    lambda group: group.field("items").list_any(
        lambda item: item.field("quantity").gt(group.field("minimum"))
    )
)
```

An empty list satisfies `list_all` and fails `list_any`. A missing list gives a
missing decision. A false item decides `list_all`. A true item decides
`list_any`. Otherwise a missing item decision can leave the result missing.
Every item is evaluated, so another item's expression error still counts.
Nested expressions may refer to the enclosing item and row.

## Calendar dates

Validate the specified calendar parts before converting text.

```python
dates = qa.sources.InMemory({
    "evaluated_on": ["2024-02-29", "2025-02-30", None]
})
valid_date = qa.rules.Satisfies(ir.col("evaluated_on").is_valid_date())
check = qa.run(
    qa.Suite("dates", dataset=dates, checks=[valid_date]),
    runtime=PolarsRuntime(),
).check(valid_date)
print(f"Failing:  {check.failing}")
print(f"Skipped:  {check.skipped}")
```

```text
Failing:  1
Skipped:  1
```

The default requires a full ISO date. A year/month format checks only those
parts. See [`DateFormat`](../rules/date-format.md) for directives and literal
characters.

## Patterns

Use an explicit character set when engines interpret a shorthand differently.

```python
try:
    qa.rules.Matches("sku", r"^\w+$")
except ValueError as error:
    print(f"Refused:  {error}")
```

```text
Refused:  pattern '^\\w+$' uses \w, which regex engines interpret differently; write the characters you mean, such as [A-Za-z0-9_]
```

A pattern searches within present text. Use anchors to constrain the beginning
and end. Use explicit ranges such as `[0-9]`. Portable patterns exclude `\d`,
`\w`, `\s` and their uppercase forms, word boundaries, named characters, octal
escapes, inline comments and open lower bounds such as `{,3}`. Inside a set,
escape a literal opening bracket. Avoid `&&`, `--`, `~~` and `||`. Inline flags
`m` and `s` control multiline anchors and dot matching. An engine can reject a
syntactically portable pattern it cannot compute. See its [source
page](../sources/README.md).

## Arithmetic

Compare the components of a transaction with its recorded total.

```python
scores = qa.sources.InMemory({
    "current": [85, 91],
    "proactive": [64, 91],
    "reactive": [0, 0],
})
reconciles = qa.rules.Satisfies(
    ir.col("current").eq(ir.col("proactive") + ir.col("reactive"))
)
check = qa.run(
    qa.Suite("scores", dataset=scores, checks=[reconciles]),
    runtime=PolarsRuntime(),
).check(reconciles)
print(f"Failing:  {check.failing}")
```

```text
Failing:  1
```

```python
positions = qa.sources.InMemory({
    "quantity": [100, 250, 40],
    "price": [12.5, 3.2, 7.25],
    "market_value": [1250.0, 800.0, 291.0],
})
priced = qa.rules.Satisfies(
    (ir.col("quantity") * ir.col("price")).near(
        ir.col("market_value"),
        within=0.005,
    )
)
check = qa.run(
    qa.Suite("positions", dataset=positions, checks=[priced]),
    runtime=PolarsRuntime(),
).check(priced)
print(f"Statement:  {check.statement}")
print(f"Failing:    {check.failing}")
```

```text
Statement:  quantity × price is within 0.005 of market_value. Rows are skipped if a missing value leaves the condition undecided.
Failing:    1
```

Arithmetic accepts integer, floating-point and decimal expressions. Integer
operations use signed 64-bit results. A row overflows if an exact result cannot
fit. Integer/float arithmetic rejects a row when an integer exceeds the
permitted exact-conversion range. Integer/decimal arithmetic stays exact.
Decimal/float mixing and a decimal result needing more than 38 digits cause a
type error when the runtime checks the column types. Division takes integers or
floats and returns float64. Division by zero makes the row invalid. Missing
operands produce a missing value.

Use `.parse(pa.int64())` to convert text explicitly. A bad conversion is
invalid even inside a condition. Use [Row selection](select-rows.md) for
restrictions on a suite's `where=`.

## Numbers

Compare compatible numeric families. Different integer widths can compare, and
a comparison literal need not fit the column's storage width. Exact comparisons
of integers and decimals have no rounding allowance. Float equality compares
stored values. NaN is missing by default. With `missing=[]`, it compares equal
to NaN and above other numbers.

Use `.near()` for the rounding allowance of floating-point expressions. Add
`within=` for a business tolerance in the same units. A computed divisor has no
bounded rounding allowance here. Use a column or a literal divisor. For integer
or decimal comparisons, omit `within=`. A mean has a separate runtime accuracy
bound that depends on the number and magnitude of its inputs. See [Testing
checks](../testing.md).
