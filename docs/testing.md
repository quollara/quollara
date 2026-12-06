# Testing checks

`qa.testing.evaluate` runs one declared check on example rows using Quollara’s
reference implementation. Use it before a production job to test the
requirement with the person who owns the data. Inspect individual verdicts and
assert the zero-based positions that should fail or be skipped.

## Boundary values

Try the requirement on a passing value, a boundary and a missing value.

```python
import quollara as qa

positive = qa.rules.Between("quantity", low=1)
rows = [{"quantity": 1}, {"quantity": 0}, {"quantity": None}]
tried = qa.testing.evaluate(positive, rows)
for row, verdict in zip(rows, tried.verdicts):
    print(f"{row}:  {verdict}")
assert tried.failing == (1,)
assert tried.skipped == (2,)
```

```text
{'quantity': 1}:  passes
{'quantity': 0}:  fails
{'quantity': None}:  skipped: quantity is missing
```

## Selected rows

Add a row condition and inspect which rows it excludes.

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

```python
assert tried.failing == (0,)
assert tried.skipped == (1,)
assert not tried.passed
```

## Types and invalid rows

Use a typed expression to exercise a conversion failure.

```python
import pyarrow as pa

quantity = ir.col("raw").parse(pa.int64())
check = qa.rules.Satisfies(quantity.gt(0), where=ir.col("paid").eq(True))
sample = [{"paid": True, "raw": "ten"}, {"paid": False, "raw": "0"}]
trial = qa.testing.evaluate(
    check,
    sample,
    schema={"raw": pa.string(), "paid": pa.bool_()},
)
print(f"Invalid rows:  {list(trial.invalid)}")
for row, verdict in zip(sample, trial.verdicts):
    print(f"{row}:  {verdict}")
```

```text
Invalid rows:  [0]
{'paid': True, 'raw': 'ten'}:  invalid: raw is not a valid int64
{'paid': False, 'raw': '0'}:  out of scope
```

An omitted field gives a missing value in that row. Supply a schema or typed
Arrow table for all-missing columns. Pass `missing=` to reproduce suite
markers. An incompatible column type raises the error a run would record for
the check. An aggregate-only rule reports its decision without row verdicts.

Reference evaluation computes the exact mean of the stored values and rounds
once to float. A runtime mean can differ within the accuracy bound of
`ir.Mean`. Cancellation can make that difference large relative to a small
mean. Use a tolerance appropriate to the decision.
