# Deliveries

A delivery is the data a producer sends for one occasion, such as one day's
file or one month's partition of a table. `qa.Delivery` declares its
contract: how to find the delivery, the columns it must have, and the fewest
rows it must hold. Give the contract to a suite as `delivery=`, and the run
checks the delivery before it checks any row.

A late file, a file that cannot be read and a changed column each need a
different response. A delivery check tells you which one happened, with a
reason code to take to the producer. Its records also show over time whether
each producer keeps the contract and delivers on time.

## The steps of a delivery

A run decides a delivery in four steps, in this order:

| Step | What it decides | A reason when it fails |
| --- | --- | --- |
| `availability` | The delivery is there, and up to date if you declared a time. | `file_missing` |
| `readable` | The delivery can be read: it is not damaged or malformed. | `data_invalid` |
| `expected_schema` | Its columns, their types and their order are as agreed. Only with an expected schema. | `columns_mismatch` |
| `rows` | It holds at least the minimum number of rows, 1 by default. | `rows_too_few` |

When a step fails, the later steps and every check are `not_run`, and each
names the step that stopped it. The run fails. [Reason codes](../reasons.md)
lists every reason and what it means.

## Check a delivery

This suite checks a daily prices file. Its contract says that the file must
be there, have the columns `id` and `price` with these types, and hold at
least one row.

```python
from pathlib import Path

import pyarrow as pa

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

Path("prices.csv").write_text("id,price\n001,12.50\n", encoding="utf-8")
prices = qa.sources.File(
    "prices.csv",
    format=qa.formats.Csv(schema={"price": pa.float64()}),
)
contract = qa.Delivery(
    availability=qa.delivery.File(),
    expected_schema=qa.Schema([("id", pa.string()), ("price", pa.float64())]),
    min_rows=1,
)
suite = qa.Suite(
    "prices",
    dataset=prices,
    delivery=contract,
    checks=[qa.rules.NotNull("price")],
)
result = qa.run(suite, runtime=PolarsRuntime())

delivery = result.delivery
print(f"Delivery status:  {delivery.status.value}")
print(f"  availability:     {delivery.availability.status.value}")
print(f"  readable:         {delivery.readable.status.value}")
print(f"  expected_schema:  {delivery.expected_schema.status.value}")
print(f"  rows:             {delivery.rows.status.value}")
print(f"Check status:     {result.checks[0].status.value}")
```

```text
Delivery status:  passed
  availability:     passed
  readable:         passed
  expected_schema:  passed
  rows:             passed
Check status:     passed
```

## When a delivery breaks its contract

The next day, the producer sends a file with a third column. The expected
schema fails, so the row count is not decided and the check does not run.

```python
Path("prices.csv").write_text(
    "id,price,currency\n001,12.50,EUR\n",
    encoding="utf-8",
)
changed = qa.run(suite, runtime=PolarsRuntime())

step = changed.delivery.expected_schema
print(f"Run status:        {changed.status.value}")
print(f"Expected schema:   {step.status.value}")
print(f"  Reason:          {step.reason}")
print(f"  Message:         {step.message}")
print(f"Rows step:         {changed.delivery.rows.status.value}")
print(f"Check status:      {changed.checks[0].status.value}")
print(f"Check stopped by:  {changed.checks[0].stopped_by}")
```

```text
Run status:        failed
Expected schema:   failed
  Reason:          columns_mismatch
  Message:         extra column currency
Rows step:         not_run
Check status:      not_run
Check stopped by:  expected_schema
```

The reason and the message say what to ask the producer: here, whether the
new column is part of the agreement.

## Next steps

- [Availability](availability.md): find one file, a file written since a
  time, a month's file in a folder, or a partition of a table.
- [Schema and row count](schema.md): write the expected columns and types,
  and accept a column a producer adds.
- [What arrived](arrived.md): the delivery key that ties reruns together,
  and what the record keeps about each delivery.
- [Check a delivery on schedule](../scheduled/on-schedule.md): check each
  delivery when it is due, and try again while it is late.
- [Report](../incident-loop/report.md): use the records to measure
  whether deliveries arrive on time, and why they do not.
