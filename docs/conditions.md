# Conditions

`Satisfies` checks a condition of your own, for what no built-in rule says,
such as one column against another. Conditions are built from `ir`, Quollara's
expression language, which also gives `where=` its conditions. Each condition
means the same on every engine, and describes itself in words.

## Across columns

```python
from datetime import date

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime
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
shipped = qa.run(
    qa.Suite("shipments", dataset=shipments, checks=[shipped_after]),
    runtime=PolarsRuntime(),
)
check = shipped.check(shipped_after)
print(check.statement)
print(check.failing, check.skipped)
```

```text
shipped_at ≥ created_at. Rows are skipped if a missing value leaves the condition undecided.
1 1
```

Order 2 shipped before it was made, so it fails. Order 3 has not shipped, so
the condition cannot decide it, and the check skips it. The report names the
column that was missing.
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
sku does not match '^X'. Rows are skipped if a missing value leaves the condition undecided.
subtotal ≤ total. Rows are skipped if a missing value leaves the condition undecided.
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
check = qa.run(
    qa.Suite("dates", dataset=dates, checks=[valid_date]), runtime=PolarsRuntime()
).check(valid_date)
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

`+`, `-`, `*` and `/`, or `.add()`, `.sub()`, `.mul()` and `.div()`, compute
with columns within the condition, so a row can be reconciled without adding a
column to the source. `-x`, or `.neg()`, negates a value, and `abs(x)`, or
`.abs()`, is its absolute value.

```python
scores = qa.sources.InMemory(
    {"current": [85, 91], "proactive": [64, 91], "reactive": [0, 0]}
)
reconciles = qa.rules.Satisfies(
    ir.col("current").eq(ir.col("proactive") + ir.col("reactive"))
)
check = qa.run(
    qa.Suite("scores", dataset=scores, checks=[reconciles]), runtime=PolarsRuntime()
).check(reconciles)
print(check.failing)
```

```text
1
```

A position's market value is its quantity times its price, kept to the cent.
The check's sentence writes the arithmetic with the signs people use:

```python
positions = qa.sources.InMemory(
    {
        "quantity": [100, 250, 40],
        "price": [12.5, 3.2, 7.25],
        "market_value": [1250.0, 800.0, 291.0],
    }
)
priced = qa.rules.Satisfies(
    (ir.col("quantity") * ir.col("price")).near(ir.col("market_value"), within=0.005)
)
print(priced.describe())
check = qa.run(
    qa.Suite("positions", dataset=positions, checks=[priced]), runtime=PolarsRuntime()
).check(priced)
print(check.failing)
```

```text
quantity × price is within 0.005 of market_value. Rows are skipped if a missing value leaves the condition undecided.
1
```

Arithmetic takes integers, floats and decimals, and gives the same result on
every engine. Integers compute in 64 bits, and a result that does not fit is
never wrapped around. An integer with a float is converted to a 64-bit float,
which is exact for integers up to 2⁵³ in size; a larger one fails its row. An
integer with a decimal is read as a decimal, exactly. A decimal with a float is
refused before the run, since decimals are exact and floats are not; declare
one number type for both.

Decimals add and subtract at the same scale, with enough precision for one more
digit. A product of decimals keeps every digit: its scale is the sum of the two
scales. A decimal result that could need more than 38 digits is refused before
the run. Floats widen to 64 bits and follow the usual floating-point
arithmetic.

Division always gives a 64-bit float. Integers and floats divide, and a row
whose divisor is zero fails, so a quotient is never silently infinite. Decimals
do not divide yet: engines disagree on the scale of a decimal quotient, so it
has no result that means the same everywhere. A missing operand, in any
operation, gives a missing result, and the check skips the row.

A row where arithmetic fails, because a result does not fit, a divisor is zero,
or an integer is too large to convert to a float exactly, is invalid for the
checks that compute it. The check counts it as `invalid`, judges the other
rows, and counts the invalid row against what it requires, as it would a
failing row. The failure is never decided away by the other side of `&` or
`|`. `ir.fails(expression)` is true where an expression fails on the row.  A suite's
`where=` cannot compute arithmetic, since a row where it fails could be
neither kept nor left out of the run.

`.parse(pa.int64())` reads text as a type, by the same rules as a file's
declared columns; a value that does not fit fails on its row.

## Numbers

Integers and decimals are exact within their ranges. Floats follow IEEE 754
arithmetic, so `0.1 + 0.2` is not `0.3`. Comparisons use the stored values,
with no hidden tolerance. A condition sees what the suite counts as missing,
as every check does (see [what counts as missing](checks.md#what-counts-as-missing)):
by default a NaN is missing, so `ir.col("price").is_null()` is true for it,
and `ir.col("price").gt(0)` is missing, as for an empty price. In a suite
with `missing=[]`, a NaN is a value: it equals NaN, and sorts above every
other number. `.is_not_null()` selects the present values, including zero
and infinities.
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

Products and quotients round too, once more each, and `.near()` allows for
that by the sizes of the values they multiply or divide: the market value
above holds to half a cent at any size. Where a divisor is itself computed,
such as `a / (b + c)`, its rounding has no bound, so `.near()` refuses it;
divide by a column or a number.

`.near()` compares integers and decimals exactly, as `.eq()` does, and refuses
`within=` for them. `.eq()` on floats compares the stored values exactly.
