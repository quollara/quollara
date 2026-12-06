# What arrived

<!-- live -->

Each run of a delivery records what arrived: which delivery it was, how many
rows it held, when its data was written, and what identifies its data. This
evidence answers the questions that come after an incident: which file did
the run check, did the producer send new data or the same bytes again, and
when did the data become usable?

## The delivery key

A delivery is named by the values you give its availability adapter, such as
`month=date(2024, 1, 1)`. The run writes them as the delivery's key. Every
run for the same values has the same key, so a rerun after a fix is recorded
under the delivery it fixes, with its own run ID.

```python
from datetime import date

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

TLC = "https://d37ci6vzurychx.cloudfront.net/trip-data"


def monthly_trips(month: date) -> qa.Suite:
    """Declares the checks of one month's trip file.

    Args:
        month: The first day of the month the file is for.

    Returns:
        A suite whose delivery is that month's file.
    """
    return qa.Suite(
        "green_taxi_trips",
        dataset=qa.sources.File(f"{TLC}/green_tripdata_{month:%Y-%m}.parquet"),
        delivery=qa.Delivery(availability=qa.delivery.File(month=month)),
        checks=[qa.rules.NotNull("lpep_pickup_datetime")],
    )


first = qa.run(monthly_trips(date(2024, 1, 1)), runtime=PolarsRuntime())
rerun = qa.run(monthly_trips(date(2024, 1, 1)), runtime=PolarsRuntime())
print(f"Delivery key:       {first.delivery.key}")
print(f"Same key on rerun:  {first.delivery.key == rerun.delivery.key}")
print(f"Same run ID:        {first.run_id == rerun.run_id}")
```

```text
Delivery key:       month=2024-01-01
Same key on rerun:  True
Same run ID:        False
```

The key writes each value as `name=value`, sorted by name and joined by `/`.
Text is quoted, so `n=1` and `n="1"` are different deliveries:
`day=2026-11-12/region="eu"`. Use the same names and types for every run of a
suite, such as a `month` date, so that its keys line up with your calendar.

## What the run keeps

For each delivery, the result keeps the rows it held, when its data was last
written, as the source says, and its data version. The data version
identifies the data: the same version means the same data.

```python
february = qa.run(monthly_trips(date(2024, 2, 1)), runtime=PolarsRuntime())
for run in (first, february):
    arrived = run.delivery
    print(f"Delivery key:    {arrived.key}")
    print(f"  Rows:          {arrived.observed_rows}")
    print(f"  Written at:    {arrived.written_at}")
    print(f"  Data version:  {arrived.data_version}")
same_bytes = first.delivery.data_version == rerun.delivery.data_version
print(f"January's rerun read the same data:  {same_bytes}")
```

```text
Delivery key:    month=2024-01-01
  Rows:          56551
  Written at:    2024-03-21 15:35:45+00:00
  Data version:  sha256:1512a953bed564ac68dcb622827424dfb4f68ad93c2a4572e50ef6ab0b09c1ad
Delivery key:    month=2024-02-01
  Rows:          53577
  Written at:    2024-04-19 18:22:44+00:00
  Data version:  sha256:cb7eb405ee7e795c9fd6b8ad1b291f46f4e0a1cd60a57067b0aaca2420e8bc5d
January's rerun read the same data:  True
```

A file's data version is its SHA-256. A table partition has no write time or
data version of its own, so both are `None` for a `TablePartition`; the
source's evidence of the whole table is in `result.source`. See
[Results](../results.md#what-the-run-read).

## The record of a delivery

The run record keeps all of this, with the delivery's declaration, the
outcome of each step, and each schema mismatch. It also keeps when the run
looked for the delivery. Save the record of every run, and the records show,
for each delivery, every attempt, when it arrived and when it passed. See
[Run records](../records.md), [Record tables](../record-tables.md) and
[Measure delivery SLOs](../analysis.md).
