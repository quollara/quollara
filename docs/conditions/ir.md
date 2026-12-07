# Intermediate representation (IR)

IR is the language in which you write conditions and the aggregations of a
custom rule. You write it in Python with the `ir` module. IR is short for
intermediate representation: the form between the Python you write and the
work that an engine does. An IR value that you write computes nothing. It is a description, made of nodes. When a suite
runs, the run checks the nodes against the column types of the data it
reads. Then the runtime translates the nodes into the terms of its engine: a
Polars expression, or SQL in the dialect of the database.

Quollara defines what each node means, also for missing values, NaN and
exact decimals. Every runtime computes that meaning, or reports `error` for a
check that it cannot compute as defined. Thus a condition gives the same
answer on every runtime. You can move a suite to a different engine without
a change to its conditions, and you can compare the records of runs on
different engines.

<picture>
<source media="(prefers-color-scheme: dark)" srcset="../assets/diagrams/ir-dark.svg">
<img src="../assets/diagrams/ir-light.svg" alt="A condition from Python, to its nodes, to each engine">
</picture>

The diagram follows one condition: the order shipped on or after the day it
was created. The Python code builds three nodes, a comparison and the two
columns it compares. Each runtime writes the same nodes in the terms of its
engine, inside the work it does for the check. The SQL of each engine has its
own dialect, such as the quotes around a column name.

## Expressions, conditions and aggregations

IR has three kinds of value. Each kind builds on the kind before it.

| Kind | Its value | Examples | Where you use it |
| --- | --- | --- | --- |
| Expression | One value for each row | `ir.col("price")`, `ir.lit(0)`, `ir.col("quantity") * ir.col("price")` | In conditions and aggregations |
| Condition | True, false or missing for each row | `ir.col("price").gt(0)`, `ir.col("email").is_null()` | `qa.rules.Satisfies`, `where=`, and the `failing_rows()` of a custom rule |
| Aggregation | One value for all the rows | `ir.count_where(ir.col("price").le(0))`, `ir.mean(ir.col("price"))` | The `metrics()` of a custom rule |

A condition is an expression whose value is true or false, so a condition
can go where an expression can go. Each value is made of nodes. A node is
one part of a value, such as a column, a literal value or a comparison. Error
messages use these names, such as "is not an IR expression" or "IR nodes have
no truth value".

```python
import quollara as qa
from quollara.core import ir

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

A value prints as the code that builds it. The aggregation counts the rows
whose line total is more than 1000. A custom rule compares such a count with
a limit to decide its outcome. See [Custom rules](../custom-rules.md).

## What the record keeps

The record of a run keeps each condition as a tree of its nodes.

```python
import json
from datetime import date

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
check = qa.rules.Satisfies(ir.col("shipped_at").ge(ir.col("created_at")))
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

These are the nodes of the diagram. Each node says what it is, so a tool can
read the condition from the record without Python. The version of the check
comes from its definition, so a changed condition gives a new check version.
Thus the records show when a requirement changed. See [Run
records](../records.md).

## Next

[Write conditions](write.md) shows conditions across columns, on nested
fields and lists, on dates, with patterns and with arithmetic. The
[reference](../reference/conditions.md) lists every function and method of
the `ir` module.
