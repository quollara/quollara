# Testing your checks

`qa.testing.evaluate` tries a check on a few rows you write, and shows what it
does with each one, before it meets any real data. Use it to confirm that a
check means what you intended, whether you wrote it or an agent did.

```python
import quollara as qa
from quollara.core import ir

paid = ir.col("status").eq("paid")
tried = qa.testing.evaluate(
    qa.rules.Satisfies(ir.col("amount").gt(0), where=paid),
    [
        {"status": "paid", "amount": 0.0},
        {"status": "paid", "amount": None},
        {"status": None, "amount": None},
        {"status": "paid", "amount": 40.0},
    ],
)
print(tried)
```

```text
For rows where status is 'paid', amount > 0. Rows are skipped if a missing value leaves the condition undecided.

row  status  amount  verdict
0    'paid'  0.0     fails
1    'paid'  —       skipped: amount is missing
2    —       —       out of scope
3    'paid'  40.0    passes

The check fails on these rows: 1 of 2 rows does not satisfy it
```

Row 1 shows that a missing amount is skipped, not failed. If it should fail,
add `NotNull("amount", where=paid)`, and try that too.

## Verdicts

A row is out of scope where `where=` does not select it. It is invalid, with
the reason, where one of the check's expressions, or its `where=`, fails on
it. Otherwise it fails, is skipped because a value the check needs is missing,
or passes. A custom rule that decides only from aggregates gives no verdict
per row; the last line says what it decided.

## In your tests

`tried.failing`, `tried.skipped` and `tried.invalid` are row positions, and
`tried.passed` is the outcome, so an assertion pins what a check means:

```python
assert tried.failing == (0,)
assert tried.skipped == (1,)
assert not tried.passed
```

In a notebook, the result shows as a table.

## Types

Rows are typed the way `InMemory` types a dict, so a column of only `None` has
no type, and a key that a row leaves out is missing in that row. Declare types
that match your data with `schema={"created_at": pa.date32()}`, or pass a
pyarrow table. A check that cannot run on those types raises the error a run
would report.

## No engine

`evaluate` computes with Quollara's definition of each expression, in plain
Python, so it shows what every runtime must compute. That suits a few example
rows; use `qa.run` for data.

The quick test computes the exact mean of the stored values, rounded once to a
float. A run's mean may differ in its last digits, within the accuracy
`ir.Mean` defines, and cancellation can make the difference large relative to
a small mean. A check with bounds tighter than that accuracy can therefore pass
in the quick test and fail in a run, so choose a tolerance suited to your
data.
