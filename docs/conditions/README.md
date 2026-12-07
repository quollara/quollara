# Conditions

A condition is a statement about the values in one row, such as "the order
shipped on or after the day it was created". Use a condition as a
requirement, with `qa.rules.Satisfies`, and to choose the rows a check
applies to, with `where=`. A custom rule also uses conditions to say what it
computes.

The built-in rules cover the common requirements. A condition covers the
rest, such as a requirement across columns, without a change to the source.
You write a condition once, with [`ir`](ir.md), and every runtime computes
it with the same meaning.

## Write a condition

Import the `ir` module. Build the condition from columns, with `ir.col` and
the methods of a column.

```python
import quollara as qa
from quollara.core import ir

shipped_in_order = ir.col("shipped_at").ge(ir.col("created_at"))
check = qa.rules.Satisfies(shipped_in_order)
print(f"Condition:  {shipped_in_order}")
print(f"Statement:  {check.describe()}")
```

```text
Condition:  col('shipped_at').ge(col('created_at'))
Statement:  shipped_at ≥ created_at. Rows are skipped if a missing value leaves the condition undecided.
```

A condition prints as the code that builds it. The statement is the
condition in words, as reports show it. Read the statement with the data
owner, to confirm that the check means what they asked for. No data was read
yet: the check reads data only when a suite runs.

## Combine conditions

Combine conditions with `&` (and) and `|` (or), and negate a condition with
`~` (not). Compare values with `.eq()`, `.ne()`, `.lt()`, `.le()`, `.gt()`
and `.ge()`.

Python's own `==`, `and`, `or` and `not` do not build a condition. They
operate on the Python objects, so Quollara refuses what they give. This
function declares a check of a condition, and prints what Quollara says.

```python
def declare(name, build_condition) -> None:
    """Declares a check of a condition, and prints whether Quollara takes it.

    Args:
        name: What the attempt does, for the output.
        build_condition: A function that builds the condition.
    """
    print(name)
    try:
        qa.rules.Satisfies(build_condition())
    except TypeError as error:
        print(f"  Refused:   {error}")
    else:
        print("  Declared")


declare("Python ==", lambda: ir.col("status") == "shipped")
declare("Method .eq()", lambda: ir.col("status").eq("shipped"))
declare(
    "Python and",
    lambda: ir.col("quantity").gt(0) and ir.col("price").gt(0),
)
declare(
    "Operator &",
    lambda: ir.col("quantity").gt(0) & ir.col("price").gt(0),
)
declare("Text", lambda: "quantity > 0")
```

```text
Python ==
  Refused:   the bool False is not an IR expression; compare with .eq(), not ==
Method .eq()
  Declared
Python and
  Refused:   IR nodes have no truth value; use &, | and ~ instead of and, or, not
Operator &
  Declared
Text
  Refused:   'quantity > 0' (a str) is not an IR expression
```

Python's `==` compares two expression objects and gives a Boolean, which is
not a condition. Python's `and` asks whether an expression is true. An
expression has no truth value until a runtime computes it for a row, so
Quollara refuses the question. Text is not parsed: build the condition with
`ir`. The messages use the words of [the ir language](ir.md#expressions-conditions-and-aggregations):
expression and node.

## Next

[Write conditions](write.md) shows conditions across columns, on nested
fields and lists, on dates, with patterns and with arithmetic. [Select
rows](select-rows.md) shows `where=`. [The ir language](ir.md) explains what
`ir` is, how each runtime computes it, and what the record keeps.
