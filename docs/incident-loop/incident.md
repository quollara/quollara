# Handle an incident

<!-- live -->

An incident starts when data breaks an agreement, or when no one can tell
whether it did. This page handles seven incidents of the team's quarter through
the data incident loop. The first incident goes through each step of the loop
in detail. The next six show how the other kinds of incident differ.

| Trips of | What happened | Kind | Who fixes it |
| --- | --- | --- | --- |
| [1 January](#a-new-column-in-the-file) | The file has a new column. | The data contract: columns | The producer and the data owner |
| [11 December](#a-late-file) | The file arrives at 08:40. | The data contract: arrival | The producer |
| [18 December](#a-file-that-cannot-be-read) | The file is cut short. | The data contract: readable | The producer |
| [20 January](#a-day-that-nobody-checked) | Airflow's scheduler is down. | No check ran | The team |
| [5 February](#trips-without-a-passenger-count) | Too many trips have no passenger count. | A business requirement | The data owner and the producer |
| [10 February](#trips-loaded-twice) | The load writes each trip twice. | The team's pipeline | The team |
| [20 February](#the-trips-of-the-day-before) | The file holds the trips of 19 February. | A business requirement | The producer |

This page uses the files of [The data incident loop](README.md). Each code
block runs the DAG for one day with `replay.dag_run`, as Airflow would. The
team then works from the records that the checks saved. The function
`records_of` reads the records of one day's delivery, and `show` prints one
line for each check attempt: when it started, which task and try it was, its
status, and what broke an agreement or could not be checked.

```python
import hashlib
from datetime import date, datetime, time
from pathlib import Path

import polars as pl

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

import green_trips
import replay
from green_trips import Agreement
from producer import Plan
from quarter import load_twice, utc


def records_of(day: date) -> list[dict]:
    """Returns the saved records of a day's delivery, in the order they ran."""
    key = f"file_date={day:%Y-%m-%d}"
    return [
        record
        for record in green_trips.saved_records()
        if record["run"]["delivery_key"] == key
    ]


def finding(record: dict) -> str:
    """Returns what broke an agreement in a run, or could not be checked."""
    for step in record["delivery_steps"]:
        if step["status"] in ("failed", "error"):
            return f"{step['step']}: {step['reason']}"
    broken = [
        check["check_id"]
        if check["status"] == "failed"
        else f"{check['check_id']} ({check['status']})"
        for check in record["checks"]
        if check["status"] in ("failed", "error")
    ]
    return ", ".join(broken)


def show(records: list[dict]) -> None:
    """Prints one line for each check attempt."""
    for record in records:
        run = record["run"]
        started = datetime.fromisoformat(run["started_at"])
        task = run["labels"]["task_id"]
        attempt = f"try {run['labels']['try_number']}"
        status = run["status"]
        line = f"{started:%d %b %H:%M}  {task:<14}{attempt}  {status:<8}"
        print((line + finding(record)).rstrip())


pl.Config(
    tbl_formatting="ASCII_MARKDOWN",
    tbl_hide_column_data_types=True,
    tbl_hide_dataframe_shape=True,
)
```

## A new column in the file

On 1 January 2025, New York's trip files gain a column: `cbd_congestion_fee`.
The producer did not announce it.

### Detect

The DAG runs at 06:00 on 2 January for the trips of 1 January:

```python
replay.dag_run(date(2025, 1, 1))
new_year = records_of(date(2025, 1, 1))
show(new_year)
```

```text
02 Jan 06:00  check_landing try 1  failed  expected_schema: columns_mismatch
```

The task `check_landing` fails at its first attempt, and Airflow alerts the
team. The task stops the pipeline before `load`, so the dashboard keeps the
trips of 31 December and shows no data that broke the contract. The team
knows of the incident before its consumers do.

In Airflow, the log of the failed task holds the report of the run. Its
Delivery section names the step that failed and the column that the file
added:

![The log of check_landing for the trips of 1 January in Airflow: the delivery failed at its expected schema, with the extra column cbd_congestion_fee](../assets/screenshots/airflow/new-column-log.png)

### Triage

The first question is what kind of failure this is. The delivery steps of
the record answer it:

```python
landed = new_year[0]
for step in landed["delivery_steps"]:
    print(f"{step['step']:<16}{step['status']:<9}{step['statement']}")
```

```text
availability    passed   green_trips_landing has files where file_date is 2025-01-01
readable        passed   green_trips_landing can be read
expected_schema failed   green_trips_landing has the columns VendorID (int32), lpep_pickup_datetime (timestamp[us]), lpep_dropoff_datetime (timestamp[us]), store_and_fwd_flag (string), RatecodeID (int64) and 15 more, in this order, and no others
rows            not_run  green_trips_landing has at least 1 row
```

The file arrived, and it can be read. Its columns are not the agreed columns,
so the producer broke the data contract. The business requirements did not
run, so no check says anything yet about the trips themselves. The response
starts with the producer, not with a fix in the team's pipeline.

### Diagnose

The schema mismatches of the record say exactly how the columns differ:

```python
for mismatch in landed["schema_mismatches"]:
    print(f"Kind:      {mismatch['kind']}")
    print(f"Column:    {mismatch['column_name']}")
    print(f"Observed:  {mismatch['observed']}")
```

```text
Kind:      column_extra
Column:    cbd_congestion_fee
Observed:  double
```

The file has one more column, of type double, and every agreed column is as
agreed. An engineer looks at the values of the new column. The record names
the file that the run read, and its SHA-256 shows whether the file changed
since:

```python
read = landed["source_files"][0]
path = Path(read["location"])
unchanged = hashlib.sha256(path.read_bytes()).hexdigest() == read["sha256"]
print(f"File:       {path.name}")
print(f"Unchanged:  {unchanged}")
new_file = pl.read_parquet(path)
print(new_file["cbd_congestion_fee"].value_counts(sort=True))
```

```text
File:       green_trips_2025-01-01.parquet
Unchanged:  True
| cbd_congestion_fee | count |
|--------------------|-------|
| 0.0                | 959   |
| null               | 42    |
```

On 1 January, the fee is 0 on 959 trips, and missing on 42 trips. The fee
has not started yet.

### Resolve

The team opens a ticket for the producer, with the Delivery section of the
run's report. The record makes the same report as the task logged:

```python
report = qa.report.to_text(landed, width=100)
print(report[report.index("\nDelivery\n") + 1 : report.index("\nData\n")])
```

```text
Delivery
  Key               file_date=2025-01-01
  Expected          green_trips_landing has files where file_date is 2025-01-01
  Looked at         2025-01-02T06:00:00+00:00
  Availability      PASSED
  File              /data/landing/green_trips_2025-01-01.parquet
  Size              38689 bytes
  Modified at       2025-01-02T05:10:00+00:00
  SHA-256           8a9249989a53ea0f50790afb64e6baab0109bf2a01a523909718fd109f551c91
  Readable          PASSED
  Expected schema   FAILED
  Reason            columns_mismatch
  Mismatch          extra column cbd_congestion_fee
  Rows              NOT RUN
  Delivery version  aa478e4a4f16
```

The producer answers that the column is New York's congestion pricing, which
starts on 5 January: a fee of $0.75 for each trip into the central business
district. The column stays in the files. Meanwhile, the run of 3 January
fails in the same way:

```python
replay.dag_run(date(2025, 1, 2))
show(records_of(date(2025, 1, 2)))
```

```text
03 Jan 06:00  check_landing try 1  failed  expected_schema: columns_mismatch
```

### Prevent

The data owner agrees to the new column from 1 January, and asks for a
requirement on it: every fee is 0 or 0.75. The team changes the agreement in
its module:

```python
with_fee = Agreement(fee_from=date(2025, 1, 1))
fee_check = green_trips.trip_checks(date(2025, 1, 5), with_fee)[-1]
print(fee_check.describe())
```

```text
cbd_congestion_fee is one of 0.0, 0.75. Rows missing cbd_congestion_fee are skipped.
```

The data owner reads the requirement in these words and confirms that it
means what they asked for. Before the change goes live, the team tries the
check on a few example rows:

```python
print(
    qa.testing.evaluate(
        fee_check,
        [
            {"cbd_congestion_fee": 0.0},
            {"cbd_congestion_fee": 0.75},
            {"cbd_congestion_fee": 1.5},
        ],
    )
)
```

```text
cbd_congestion_fee is one of 0.0, 0.75. Rows missing cbd_congestion_fee are skipped.

row  cbd_congestion_fee  verdict
0    0.0                 passes
1    0.75                passes
2    1.5                 fails

The check fails on these rows: 1 of 3 values is not in the set
```

At 14:30 on 3 January, with the new agreement deployed, the team clears the
two failed DAG runs, and Airflow runs them again. The records of each
delivery now hold its failed attempt and its rerun:

```python
for day in (date(2025, 1, 1), date(2025, 1, 2)):
    replay.dag_run(day, with_fee, at=utc(2025, 1, 3, 14, 30), try_number=2)
    show(records_of(day))
landings = [
    record["run"]
    for record in records_of(date(2025, 1, 1))
    if record["run"]["labels"]["task_id"] == "check_landing"
]
before, after = (run["delivery_version"][:12] for run in landings)
print(f"Delivery version:  {before} before, {after} after")
```

```text
02 Jan 06:00  check_landing try 1  failed  expected_schema: columns_mismatch
03 Jan 14:30  check_landing try 2  passed
03 Jan 14:40  check_lake    try 1  passed
03 Jan 06:00  check_landing try 1  failed  expected_schema: columns_mismatch
03 Jan 14:30  check_landing try 2  passed
03 Jan 14:40  check_lake    try 1  passed
Delivery version:  aa478e4a4f16 before, decf0248322c after
```

Both days pass, and the consumers have the trips of 1 and 2 January. The
records of the reruns have the same delivery keys as the failed attempts, so
they confirm the recovery of each delivery. The new delivery version shows
that the agreement changed, not the data. From now on, every file is held to
the new column and its values.

## A late file

On 12 December, the producer writes the file of 11 December at 08:40, not by
06:00:

```python
replay.dag_run(date(2024, 12, 11), plan=Plan(written_at=time(8, 40)))
late = records_of(date(2024, 12, 11))
show(late)
written = datetime.fromisoformat(late[-2]["run"]["delivery_written_at"])
print(f"Written at:  {written:%d %b %H:%M}")
```

```text
12 Dec 06:00  check_landing try 1  failed  availability: file_missing
12 Dec 07:00  check_landing try 2  failed  availability: file_missing
12 Dec 08:00  check_landing try 3  failed  availability: file_missing
12 Dec 09:00  check_landing try 4  passed
12 Dec 09:10  check_lake    try 1  passed
Written at:  12 Dec 08:40
```

The first three attempts find no file. The reason `file_missing` says that the
delivery is not there, which is the producer's side of the contract. The file
was written at 08:40, so the producer was late by 2 hours and 40 minutes. The
fourth attempt passes, and the trips are usable at 09:10, 2 hours and 10
minutes after the team's service level. The team tells the consumers of the
dashboard. The [Report](report.md) counts how often the producer is late, so
the team can raise it with the producer with numbers.

## A file that cannot be read

On 19 December, the file of 18 December is cut short:

```python
cut_short = Plan(cut_short=True, replaced_at=time(10, 30))
replay.dag_run(date(2024, 12, 18), plan=cut_short)
show(records_of(date(2024, 12, 18)))
```

```text
19 Dec 06:00  check_landing try 1  failed  readable: data_invalid
```

The file is there, but the reason `data_invalid` says that it is not valid in
its format. Another attempt cannot fix a broken file, so the task fails at
once. The team asks the producer for the file again. The producer replaces it
at 10:30, and the team clears the DAG run at 11:00:

```python
replay.dag_run(
    date(2024, 12, 18),
    plan=cut_short,
    at=utc(2024, 12, 19, 11),
    try_number=2,
)
show(records_of(date(2024, 12, 18)))
```

```text
19 Dec 06:00  check_landing try 1  failed  readable: data_invalid
19 Dec 11:00  check_landing try 2  passed
19 Dec 11:10  check_lake    try 1  passed
```

## A day that nobody checked

On the morning of 21 January, Airflow's scheduler is down. The DAG does not
run, so no check looks at the trips of 20 January, and no check fails. At
09:40, a consumer reports that the dashboard has no trips of 20 January. The
records show that no run looked at that delivery:

```python
print(f"Records of 20 January:  {len(records_of(date(2025, 1, 20)))}")
```

```text
Records of 20 January:  0
```

A check that never ran cannot fail. The records hold only what ran, so the
team finds such a day by comparing the records with the deliveries that it
expects. The [Report](report.md) does this for each day. The scheduler is
back at 11:00, and Airflow runs the DAG run it missed:

```python
replay.dag_run(date(2025, 1, 20), with_fee, at=utc(2025, 1, 21, 11))
show(records_of(date(2025, 1, 20)))
```

```text
21 Jan 11:00  check_landing try 1  passed
21 Jan 11:10  check_lake    try 1  passed
```

## Trips without a passenger count

On 6 February, too many trips of 5 February have no passenger count:

```python
replay.dag_run(date(2025, 2, 5), with_fee)
counted = records_of(date(2025, 2, 5))
show(counted)
```

```text
06 Feb 06:00  check_landing try 1  failed  not_null:passenger_count
```

The delivery is as agreed, and a business requirement failed. The record
says by how much:

```python
check = next(c for c in counted[0]["checks"] if c["status"] == "failed")
print(f"Required:  {check['statement']}")
print(f"Observed:  {float(check['observed']):.2%}")
print(f"Failing:   {check['message']}")
```

```text
Required:  passenger_count is present in at least 94% of rows
Observed:  93.78%
Failing:   114 of 1834 rows are missing passenger_count
```

The record counts the failing rows, but it does not keep them. To see which
trips break the requirement, an engineer runs the suite again on the same
file, and collects some of the failing rows:

```python
failures = qa.FailingRows(limit=5)
qa.run(
    green_trips.landing_suite(date(2025, 2, 5), with_fee),
    runtime=PolarsRuntime(),
    failing_rows=failures,
)
rows = pl.from_arrow(failures.for_check("not_null:passenger_count"))
print(
    rows.select(
        "VendorID",
        "passenger_count",
        "payment_type",
        "RatecodeID",
        "trip_type",
        "fare_amount",
    )
)
```

```text
| VendorID | passenger_count | payment_type | RatecodeID | trip_type | fare_amount |
|----------|-----------------|--------------|------------|-----------|-------------|
| 2        | null            | null         | null       | null      | 26.78       |
| 2        | null            | null         | null       | null      | 71.25       |
| 2        | null            | null         | null       | null      | 19.5        |
| 6        | null            | null         | null       | null      | 2.9         |
| 6        | null            | null         | null       | null      | 2.9         |
```

The trips without a passenger count have no payment type, rate code or trip
type either. They are whole trips sent without their meter details. The team
asks the producer why. The data owner decides that the dashboard needs the
trips more than the passenger counts, and accepts a passenger count on 90% of
trips while the producer looks into it. The team deploys the change at 14:00
and clears the DAG run:

```python
relaxed = Agreement(fee_from=date(2025, 1, 1), passengers_present=0.9)
replay.dag_run(
    date(2025, 2, 5),
    relaxed,
    at=utc(2025, 2, 6, 14, 30),
    try_number=2,
)
show(records_of(date(2025, 2, 5)))
```

```text
06 Feb 06:00  check_landing try 1  failed  not_null:passenger_count
06 Feb 14:30  check_landing try 2  passed
06 Feb 14:40  check_lake    try 1  passed
```

A relaxed requirement lets the data through, and it can also hide a problem
that grows. The check keeps measuring the share of trips with a passenger
count, so the [Report](report.md) can show whether the share keeps falling.

## Trips loaded twice

On 10 February, the team releases a new version of its load task. It writes
each trip twice. On 11 February:

```python
replay.dag_run(date(2025, 2, 10), relaxed, load=load_twice)
show(records_of(date(2025, 2, 10)))
```

```text
11 Feb 06:00  check_landing try 1  passed
11 Feb 06:10  check_lake    try 1  failed  one_record_per_trip
```

The landing check passed and the lake check failed, for the same delivery. The
producer's file is as agreed, so the fault is in the team's own pipeline. The
lake check stopped the pipeline before the consumers saw the duplicates. The
team fixes the release, and at 10:00 on 13 February clears the tasks `load`
and `check_lake` of each affected DAG run:

```python
replay.load_and_check_lake(
    date(2025, 2, 10),
    relaxed,
    at=utc(2025, 2, 13, 10),
    try_number=2,
)
show(records_of(date(2025, 2, 10)))
```

```text
11 Feb 06:00  check_landing try 1  passed
11 Feb 06:10  check_lake    try 1  failed  one_record_per_trip
13 Feb 10:05  check_lake    try 2  passed
```

## The trips of the day before

On 21 February, the producer sends the trips of 19 February again, under the
name of 20 February:

```python
replay.dag_run(date(2025, 2, 19), relaxed)
resent = Plan(trips_of=date(2025, 2, 19), replaced_at=time(12))
replay.dag_run(date(2025, 2, 20), relaxed, plan=resent)
nineteenth = records_of(date(2025, 2, 19))
twentieth = records_of(date(2025, 2, 20))
show(twentieth)
same = (
    nineteenth[0]["run"]["delivery_data_version"]
    == twentieth[0]["run"]["delivery_data_version"]
)
print(f"Same data as 19 February:  {same}")
```

```text
21 Feb 06:00  check_landing try 1  failed  trips_of_the_day
Same data as 19 February:  True
```

The file is there, readable and as agreed, so a delivery check alone would
pass it. The requirement `trips_of_the_day` fails, because no trip in the file
is of 20 February. The data version of the delivery is the same as the day
before, so the file holds the same trips as the file of 19 February. The
producer replaces the file at 12:00, and the team clears the DAG run at 12:30.

## Next

The incidents of this page happen across the whole quarter.
[Report](report.md) runs the quarter from its first day to its last, and
answers questions about all of it: how often each kind of incident happened,
how late the trips were, and which agreements the producer and the team kept.
