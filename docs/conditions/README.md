# Conditions

A condition is a statement about the values in one row, such as "the order
shipped on or after the day it was created". Use a condition as a
requirement, with `qa.rules.Satisfies`, and to choose the rows a check
applies to, with `where=`. A custom rule also uses conditions to say what it
computes.

You write conditions with `ir`, Quollara's expression language. IR means
intermediate representation: the form between the Python you write and the
work that an engine does. A condition that you write computes nothing. It is
a value that describes the condition. When a suite runs, the run checks the
condition against the column types of the data it reads. Then the runtime
translates the condition into the terms of its engine: a Polars expression,
or SQL in the dialect of the database.

Quollara defines what each expression means, also for missing values, NaN
and exact decimals. Every runtime computes that meaning, or reports `error`
for a check that it cannot compute as defined. Thus a condition gives the
same answer on every runtime. You can move a suite to a different engine
without a change to its conditions, and you can compare the records of runs
on different engines.

<picture>
<source media="(prefers-color-scheme: dark)" srcset="../assets/diagrams/ir-dark.svg">
<img src="../assets/diagrams/ir-light.svg" alt="A condition from Python, to its nodes, to each engine">
</picture>

The diagram follows the condition of the next section. The Python code
builds three nodes: a comparison and the two columns it compares. Each
runtime writes the same nodes in the terms of its engine, inside the work it
does for the check. The SQL of each engine has its own dialect, such as the
quotes around a column name.

## Write a condition

Import the `ir` module. Build the condition from columns, with `ir.col` and
the methods of a column.

```python
from datetime import date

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

## Expressions, conditions and aggregations

`ir` has three kinds of value. Each kind builds on the kind before it.

| Kind | Its value | Examples | Where you use it |
| --- | --- | --- | --- |
| Expression | One value for each row | `ir.col("price")`, `ir.lit(0)`, `ir.col("quantity") * ir.col("price")` | In conditions and aggregations |
| Condition | True, false or missing for each row | `ir.col("price").gt(0)`, `ir.col("email").is_null()` | `qa.rules.Satisfies`, `where=`, and the `failing_rows()` of a custom rule |
| Aggregation | One value for all the rows | `ir.count_where(ir.col("price").le(0))`, `ir.mean(ir.col("price"))` | The `metrics()` of a custom rule |

A condition is an expression whose value is true or false, so a condition
can go where an expression can go. Each value is made of nodes. A node is
one part of a value, such as a column, a literal value or a comparison. Error
messages use these names, such as "is not an IR expression".

```python
line_total = ir.col("quantity") * ir.col("price")
large_line = line_total.gt(1000)
large_lines = ir.count_where(large_line)
print(f"Expression:   {line_total}")
print(f"Condition:    {large_line}")
print(f"Aggregation:  {large_lines}")
```

```text
Expression:   col('quantity').mul(col('price'))
Condition:    col('quantity').mul(col('price')).gt(1000)
Aggregation:  count_where(col('quantity').mul(col('price')).gt(1000))
```

The aggregation counts the rows whose line total is more than 1000. A custom
rule compares such a count with a limit to decide its outcome. See [Custom
rules](../custom-rules.md).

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
`ir`.

## What the record keeps

A condition is data. The record of a run keeps each condition as a tree of
its nodes.

```python
import json

from quollara.runtimes.polars import PolarsRuntime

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
result = qa.run(
    qa.Suite("shipments", dataset=shipments, checks=[check]),
    runtime=PolarsRuntime(),
)
definition = result.check(check).definition.to_dict()["definition"]
print(json.dumps(definition["fields"]["condition"], indent=2))
```

```text
{
  "node": "compare",
  "op": "ge",
  "left": {
    "node": "col",
    "name": "shipped_at"
  },
  "right": {
    "node": "col",
    "name": "created_at"
  }
}
```

Each node says what it is. A tool can read the condition from the record
without Python. The version of the check comes from its definition, so a
changed condition gives a new check version. Thus the records show when a
requirement changed. See [Run records](../records.md).

## Next

[Write conditions](write.md) shows conditions across columns, on nested
fields and lists, on dates, with patterns and with arithmetic. [Select
rows](select-rows.md) shows `where=`. The [reference](../reference/conditions.md)
lists every function and method of `ir`.
