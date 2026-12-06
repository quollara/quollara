# Run a suite

`qa.run` checks the data against a suite. It reads the data once, computes
every check on that read, and returns a result that says what it found. This
page shows how to run a suite, what to give the run, and what comes back.

A suite says *what* to check. The run says *how* to check it and what to
collect: the runtime that computes the checks, the failing rows to load, and
the labels that tie the run to what started it.

## Run the checks

Give `qa.run` the suite and a runtime. `PolarsRuntime` reads the data and
computes the checks in your Python process.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3, None],
        "quantity": [5, 2, 250, 1],
        "status": ["new", "paid", "lost", "paid"],
    },
    name="orders",
)
suite = qa.Suite(
    "orders",
    dataset=orders,
    checks=[
        qa.rules.NotNull("order_id"),
        qa.rules.Between("quantity", 1, 100),
        qa.rules.InSet("status", ["new", "paid", "shipped"]),
    ],
)
result = qa.run(suite, runtime=PolarsRuntime())

print(f"Run status:  {result.status.value}")
print(f"Rows read:   {result.row_count}")
for check in result.checks:
    print(check.check_id)
    print(f"  Status:   {check.status.value}")
    print(f"  Message:  {check.message}")
```

```text
Run status:  failed
Rows read:   4
not_null:order_id
  Status:   failed
  Message:  1 of 4 rows is missing order_id
between:quantity
  Status:   failed
  Message:  1 of 4 values is outside [1, 100]; values range from 1 to 250
in_set:status
  Status:   failed
  Message:  1 of 4 values is not in the set
```

The result holds one result for each check, in the order of the suite. The
run's status is the worst status of its delivery steps and checks. To check a table in a
warehouse, give the run the runtime of that warehouse, such as
`BigQueryRuntime`. The checks then run inside the warehouse. See
[Runtimes](../runtimes/README.md).

## Load the failing rows

To see which rows broke a check, give the run a `qa.FailingRows`. The run
loads the failing rows from the same read as the counts. `limit` sets the
most rows to keep for each check.

```python
failures = qa.FailingRows(limit=100)
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)

for check in suite.checks:
    rows = failures.for_check(check).to_pylist()
    print(f"{check.check_id}:  {len(rows)} failing")
    for row in rows:
        print(f"  {row}")
```

```text
not_null:order_id:  1 failing
  {'order_id': None, 'quantity': 1, 'status': 'paid'}
between:quantity:  1 failing
  {'order_id': 3, 'quantity': 250, 'status': 'lost'}
in_set:status:  1 failing
  {'order_id': 3, 'quantity': 250, 'status': 'lost'}
```

The failing rows stay in memory, in the `qa.FailingRows` you gave. They are
not part of the result or its record. `failures.all()` gives every failing
row once, with the checks it broke.

## Label the run

Labels tie a run to what started it, such as a pipeline or a commit. Give
them as text, by name. Quollara keeps them in the result and its record, and
gives no name a meaning.

```python
labeled = qa.run(
    suite,
    runtime=PolarsRuntime(),
    labels={"pipeline": "daily_orders", "commit": "a1b2c3d"},
)
print(f"Labels:  {labeled.labels}")
```

```text
Labels:  {'commit': 'a1b2c3d', 'pipeline': 'daily_orders'}
```

Labels go wherever the record goes, so keep secrets and personal data out of
them.

## Find out why a run stopped

Once a run starts, `qa.run` does not raise an exception. A failure is part of
the result, with the step where the run stopped and the reason. Here a check
names a column that the data does not have. That check cannot decide, and the
other checks keep their results.

```python
typo = qa.Suite(
    "orders",
    dataset=orders,
    checks=[qa.rules.NotNull("order_id"), qa.rules.NotNull("customer")],
)
stopped = qa.run(typo, runtime=PolarsRuntime())
for check in stopped.checks:
    print(check.check_id)
    print(f"  Status:  {check.status.value}")
    if check.error is not None:
        print(f"  Step:    {check.error.step.value}")
        print(f"  Error:   {check.error.message}")
```

```text
not_null:order_id
  Status:  failed
not_null:customer
  Status:  error
  Step:    compute
  Error:   Could not compute the check: column 'customer' not found. Check the names against the data's columns.
```

Arguments that cannot make a run, such as a runtime class instead of a
runtime, raise `TypeError` before anything runs.

## Stop a pipeline on a failure

In a pipeline, save the record first, then call `raise_for_failures()`. It
raises `qa.ChecksFailedError` when the run did not pass, so the task fails.
A run whose worst status is `warned` passes.

```python
try:
    result.raise_for_failures()
except qa.ChecksFailedError as error:
    print(f"Stopped:  {error}")
```

```text
Stopped:  suite 'orders' did not pass: 3 of 3 checks did not pass: not_null:order_id (failed), between:quantity (failed), in_set:status (failed)
```

## Next steps

- [Read a result](../results.md): each check's counts, and what a run read.
- [Show a report](../reports.md) of the run, and [save its record](../records.md).
- [Choose a runtime](../runtimes/README.md) for data in a warehouse.
