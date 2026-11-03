# Conditions

`Satisfies` checks a condition of your own, for what no built-in rule says,
such as one column against another. Conditions are built from `ir`, Quollara's
expression language, which also gives `where=` its conditions. Each condition
means the same on every engine, and describes itself in words.

## Across columns

```python
from datetime import date

import quollara as qa
from quollara.core import ir

shipments = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3],
        "created_at": [date(2026, 10, 1), date(2026, 10, 2), date(2026, 10, 3)],
        "shipped_at": [date(2026, 10, 2), date(2026, 10, 1), None],
    },
    name="shipments",
)
shipped_after = qa.rules.Satisfies(ir.col("shipped_at").ge(ir.col("created_at")))
shipped = qa.run(qa.Suite("shipments", dataset=shipments, checks=[shipped_after]))
check = shipped.check(shipped_after)
print(check.statement)
print(check.failing, check.skipped)
```

```text
shipped_at ≥ created_at
1 1
```

Order 2 shipped before it was made, so it fails. Order 3 has not shipped, so
the condition cannot decide it, and the check skips it, as every rule skips a
row whose value is missing. The report names the column that was missing.
`where=` and `mostly=` work as for every rule.

Conditions compare with methods: `.eq()`, `.ne()`, `.lt()`, `.le()`, `.gt()`,
`.ge()`, `.is_in()`, `.between()`, `.matches()`, `.is_null()` and
`.is_not_null()`. Python's `==` compares two expressions as objects, so a
suite refuses a condition built with it and says to use `.eq()`. Join
conditions with `&` for "and" and `|` for "or", and negate one with `~`.

## Conditions in words

Every condition has words, which reports show as the check's sentence. A
negation reads as one: `~ir.col("sku").matches("^X")` reads "sku does not
match '^X'". A count of true conditions reads as a count:
`ir.count_true(a, b).eq(1)` reads "exactly 1 of (…; …) is true". A condition
over the items of a list reads "item.quantity > 0 for every item in
order.items". A condition without words, such as one using
`ir.is_duplicated`, shows as code.

```python
for condition in [
    ~ir.col("sku").matches("^X"),
    ir.col("subtotal").le(ir.col("total")),
]:
    print(qa.rules.Satisfies(condition).describe())
```

```text
sku does not match '^X'
subtotal ≤ total
```

`ir.count_true(first, second, ...)` counts the conditions that are true on
the current row; a false or undecided condition counts zero. It differs from
`ir.count_where(condition)`, which counts rows. When an undecided condition
must not be ignored, check the values it needs with `NotNull`.

## Nested structs and lists

Select a field of a struct with `.field()`, and an item of a list with
`.list_get()`:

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

Selections go as deep as the source and the runtime can represent; Quollara
sets no limit of its own, though engines do, and
[BigQuery allows 15 nested levels](https://docs.cloud.google.com/bigquery/docs/nested-repeated).
SQL Server has no struct or list columns.

Names are literal. `ir.col("customer.email")` selects a column of that name,
while `ir.col("customer").field("email")` selects a field of a struct. A field
that is missing, or ambiguous, is a type error. When a column holds only
untyped missing values, declare its struct or list type.

`list_len()` is the number of items, zero for an empty list and missing for a
missing list; missing items count toward it. `list_get(0)` selects the first
item and `list_get(-1)` the last. A missing parent, a missing item, or an
index past the end gives a missing value, and so does every selection after
it. To require a value, check `selection.is_not_null()`; other conditions skip
the row, as with any missing value.

Each selection keeps the exact type of what it selects, including a decimal's
precision and scale and a timestamp's unit and time zone. Reports name a
missing selection, and failing rows keep the whole original row. Several
`Satisfies` checks on the same root column need distinct names.

### Every item, or any item

`list_all` and `list_any` judge every item of a list, without selecting one:

```python
all_positive = items.list_all(lambda item: item.field("quantity").gt(0))
any_positive = items.list_any(lambda item: item.field("quantity").gt(0))
strict = items.list_all(
    lambda item: item.field("quantity").is_not_null() & item.field("quantity").gt(0)
)
# Conditions nest, and can refer to the enclosing item.
groups_valid = ir.col("groups").list_all(
    lambda group: group.field("items").list_any(
        lambda item: item.field("quantity").gt(group.field("minimum"))
    )
)
```

The function runs once, to build the condition; the runtime then judges it on
each item. A missing list gives an undecided result. An empty list satisfies
`list_all` and not `list_any`. For a list with items, one false item makes
`list_all` false, and one true item makes `list_any` true, even when other
items are undecided; otherwise an undecided item leaves the result undecided.
To make a missing quantity fail, require it, as `strict` does.

Every item is judged, so an early verdict never hides an error in a later
item. A condition on items can use the row's other columns and the enclosing
items, but not conditions that compare rows, such as `ir.is_duplicated`; apply
those to the row's result instead. Each condition gives one verdict per row,
and failing rows keep the whole row. The cost grows with the number of items
and the depth of nesting. Comparing whole collections and reading JSON or maps
by key are not supported.

## Calendar dates

`.is_valid_date()` checks that text is a real date of the calendar, which a
regular expression cannot: `2025-02-30` has the shape of a date but is not
one. A value that is not a valid date fails; a missing value is skipped, and
`NotNull` requires it.

```python
dates = qa.sources.InMemory({"evaluated_on": ["2024-02-29", "2025-02-30", None]})
valid_date = qa.rules.Satisfies(ir.col("evaluated_on").is_valid_date())
check = qa.run(qa.Suite("dates", dataset=dates, checks=[valid_date])).check(valid_date)
print(check.failing, check.skipped)
```

```text
1 1
```

The format is `%Y-%m-%d` by default. `.is_valid_date(format=)`, like the
`DateFormat` rule, takes others made of fixed-width parts: `%Y`, four digits;
`%m`, `%d`, `%H`, `%M` and `%S`, two digits each; and `%%`, with letters,
spaces and `- / . : , _` between them, such as `"%d/%m/%Y"` or
`"%Y-%m-%dT%H:%M:%S"`. A valid value has exactly the format's shape, each part
within its range, and a real day of its month, so `" 2024-01-01"`, with a
space, is not a date written `%Y-%m-%d`. Two-digit years are refused because
they guess a century, and month names because they depend on a language.
Every runtime checks the same way, and none parses the format itself.

## Arithmetic

`+`, or `.add()`, adds columns within the condition, so a row can be
reconciled without adding a column to the source:

```python
scores = qa.sources.InMemory(
    {"current": [85, 91], "proactive": [64, 91], "reactive": [0, 0]}
)
reconciles = qa.rules.Satisfies(
    ir.col("current").eq(ir.col("proactive") + ir.col("reactive"))
)
check = qa.run(qa.Suite("scores", dataset=scores, checks=[reconciles])).check(reconciles)
print(check.failing)
```

```text
1
```

Addition takes integers, floats or decimals of the same family; mixing
families is refused. Integer addition is checked for overflow of a signed
64-bit integer. Decimals must have the same scale, and enough precision for one
more digit. Floats widen to 64 bits and follow the usual floating-point
arithmetic. A missing operand gives a missing sum.

A row whose sum overflows is invalid for the checks that compute it. The check
counts it as `invalid`, judges the other rows, and counts the invalid row
against what it requires, as it would a failing row. The overflow is never
decided away by the other side of `&` or `|`. `ir.fails(expression)` is true
where an expression fails on the row.

`.parse(pa.int64())` reads text as a type, by the same rules as a file's
declared columns; a value that does not fit fails on its row.

## Numbers

Integers and decimals are exact within their ranges. Floats follow IEEE 754
arithmetic, so `0.1 + 0.2` is not `0.3`. Comparisons use the stored values,
with no hidden tolerance; NaN equals NaN, and sorts above every other number.
Only a mean is approximate: its allowed error grows with the number of values
and their average size, as `ir.Mean` defines. The error usually stays in the
last few digits, but large positive and negative values can cancel and lose a
small mean entirely.

To compare floats that were added, or stored with rounding, use `.near()`:

```python
reconciles = qa.rules.Satisfies(
    (ir.col("subtotal") + ir.col("tax")).near(ir.col("total"))
)
kept_to_the_cent = qa.rules.Satisfies(
    (ir.col("subtotal") + ir.col("tax")).near(ir.col("total"), within=0.005)
)
```

Without `within=`, floats are near when they differ by no more than storing
and adding them can cause, which grows with their size: `0.1 + 0.2` is near
`0.3`, while a cent off on a billion is not. `ir.Near` states that allowance
step by step, and every runtime computes it in the same order, so all of them
decide every row alike. `within=` adds a tolerance of your own, for data that
rounds too, such as a total kept to the cent: `1.01` is within `0.01` of
`1.0`.

`.near()` compares integers and decimals exactly, as `.eq()` does, and refuses
`within=` for them. `.eq()` on floats compares the stored values exactly.
