# Checks on some of the rows

A condition can limit one check to some of the rows, or limit a whole run to
them. Both take `where=`, and both work like a filter: a row is in scope only
where the condition is true.

## One check on some of the rows

Every rule takes `where=`. The check then runs as if the data held only the
rows the condition selects. Here the quantity of a paid order is required and
must be between 1 and 100, while other orders are not judged:

```python
import quollara as qa
from quollara.core import ir

orders = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3, 4],
        "quantity": [5, 2, 250, 1],
        "status": ["new", "paid", "lost", "paid"],
    },
    name="orders",
)
paid = ir.col("status").eq("paid")
paid_orders = qa.Suite(
    "paid orders",
    dataset=orders,
    checks=[
        qa.rules.NotNull("quantity", where=paid),
        qa.rules.Between("quantity", 1, 100, where=paid),
    ],
)
check = qa.run(paid_orders).check("between:quantity")
print(check.status.value, check.applies_to)
```

```text
passed 2
```

The check passed, because the quantity of 250 belongs to a lost order, which
the condition leaves out. The check applies to 2 rows, the paid orders, and
reports say so: its sentence ends with the condition in words, "quantity is
between 1 and 100, where status is 'paid'", and a note says "applies to 2 of 4
rows". A check that compares rows, such as `Unique`, compares only the rows in
scope.

A row the condition cannot decide, because a value it needs is missing, is
left out, as with any filter. If that value is required, add a `NotNull`
check for it.

Conditions compare with methods: `.eq()`, `.ne()`, `.lt()`, `.le()`, `.gt()`,
`.ge()`, `.is_in()`, `.between()`, `.matches()`, `.is_null()` and
`.is_not_null()`. Join them with `&` for "and" and `|` for "or", and negate one
with `~`. [Conditions](conditions.md) explains them in full.

The condition does not change the check's ID, so the same rule on the same
column with two different conditions needs `name=` on one of them.

## A run on some of the rows

A suite's own `where=` checks only the rows it selects, such as today's rows
of a table that grows by a day at a time. The run then reads only those rows,
where the source can.

```python
from datetime import date

events = qa.sources.InMemory(
    {
        "event_id": [1, 2, 3, 3, None, 4],
        "day": [date(2026, 10, 26)] * 3 + [date(2026, 10, 27)] * 3,
    },
    name="events",
)


def daily_events(day: date) -> qa.Suite:
    return qa.Suite(
        "events",
        dataset=events,
        where=ir.col("day").eq(day),
        checks=[qa.rules.NotNull("event_id"), qa.rules.Unique("event_id")],
    )


today = qa.run(daily_events(date(2026, 10, 27)))
print(today.row_count)
print(today.where)
print(today.slice)
```

```text
3
day is 2026-10-27
{'day': datetime.date(2026, 10, 27)}
```

Every check runs as if the table held only those rows, and a check's own
`where=` applies within them. Without a suite `where=`, a run checks every
row.

The date comes from your code, usually your scheduler's run date. Quollara
knows nothing of partitions or of earlier runs.

The condition decides each row from that row alone. It cannot use
`ir.is_duplicated`, which compares rows, or `+`, which can overflow. A
condition that does not fit the data, such as one naming a missing column,
stops the run while reading: no check runs, and `result.error` says why.

Reports show the condition in the Data section, as `Rows  where day is
2026-10-27`, and "Rows read" counts only those rows.

### The record of the rows asked for

When the condition is a column equal to a value, or several such conditions
joined with `&`, `result.slice` holds those values, such as
`{"day": date(2026, 10, 27)}`. It is read from the condition, not from the
data, so it is the same however the condition is written and on every runtime,
and it is kept even when the data could not be read. A run of every row has
an empty slice, `{}`. Any other condition, such as a range of days, has no
slice, `None`, and the record keeps only its words. Records use the slice to
group the runs of one day, as [reports and records](records.md) shows.

### What each source reads

BigQuery reads only the partitions the condition selects, so a table that
requires a partition filter can be checked with one. Trino pins the selected
rows of an Iceberg or Delta Lake table version, or copies only those rows. SQL
Server and Spark hold only those rows. Files, CKAN tables and data in memory
are still read whole, then filtered.

## Comparing today's rows with earlier ones

A check such as "an event ID is new today" needs the earlier rows too. Run it
in a second suite over a wider range of days, and limit the check itself to
today's rows inside its condition:

```python
from datetime import timedelta

run_date = date(2026, 10, 27)
is_today = ir.col("day").eq(run_date)
recent = qa.Suite(
    "events across days",
    dataset=events,
    where=ir.col("day").ge(run_date - timedelta(days=90)),
    checks=[
        qa.rules.Satisfies(
            ~is_today | ~ir.is_duplicated(ir.col("event_id")),
            name="new_ids_are_new",
        )
    ],
)
print(qa.run(recent).check("new_ids_are_new").failing)
```

```text
1
```

Today's event 3 repeats an ID from the day before, so it fails.
