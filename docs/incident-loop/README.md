# The data incident loop

<!-- live -->

This guide follows one data team through three months of data incidents. Each
incident goes through the steps of the [data incident
loop](../../README.md#the-data-incident-loop): detect, triage, diagnose,
resolve and prevent. At the end of the quarter, the team reports on the
quarter from the records of its runs. Each page shows the code that the team
runs and what it prints.

Use this guide to see what Quollara gives your team at each step, and how to
set up your own checks so that each incident brings its evidence with it.

| Page | What it shows |
| --- | --- |
| The data incident loop (this page) | The team, its agreements, its pipeline and its checks |
| [Handle an incident](incident.md) | Seven kinds of incident, from the first alert to the fix that prevents them |
| [Report](report.md) | The answers that operations, data owners, engineers and management need, from the records of the quarter |
| [Report in BigQuery](bigquery.md) and [Report in Snowflake](snowflake.md) | The same answers from records loaded into a warehouse |

## The team and its agreements

The team publishes the trips of New York's green taxis to its consumers. A
dashboard of fares refreshes at 07:00 UTC each morning, and a monthly report
uses the trips of the whole month. A producer delivers the trips of each day
as one Parquet file. The team's pipeline loads the file into the team's data
lake, where the consumers read it.

The team has three agreements:

| Agreement | With | What it says |
| --- | --- | --- |
| Data contract | The producer | The file of a day's trips is in the landing folder by 06:00 UTC on the next morning. It can be read, and it has the agreed columns. |
| Business requirements | The data owner | The file holds only the trips of its day. At least 99% of fares are not negative. At least 94% of trips have a passenger count. At most 2% of trips are duplicates. |
| Service level | The consumers | The trips of a day are usable in the lake by 07:00 UTC on the next morning. |

Quollara checks the first two agreements on each delivery, and records what it
found. The third agreement is a promise of the team. The team measures it from
the records, as the [Report](report.md) page shows.

The data is the green taxi trips of December 2024 to February 2025, which the
NYC Taxi and Limousine Commission publishes. The deliveries are simulated: the
commission publishes one file a month, so this guide's producer cuts each
month into one file a day. The incidents, and the times at which the producer
writes its files, are planned in [quarter.py](quarter.py).

## The pipeline

<picture>
<source media="(prefers-color-scheme: dark)" srcset="../assets/diagrams/pipeline-dark.svg">
<img src="../assets/diagrams/pipeline-light.svg" alt="The team's pipeline: the producer's trip file, then check the landed file, load the trips and check the lake, then the consumers' dashboard; both checks save run records">
</picture>

The DAG `green_trips_daily` runs in Airflow at 06:00 UTC each morning. It
handles the file of the day before in three steps, one task each:

1. Check the landed file. The task `check_landing` checks the producer's file
   in the landing folder against the data contract and the business
   requirements. While the file is not there, the task tries again every
   hour, four times.
2. Load the trips. The task `load` loads the file into the lake.
3. Check the lake. The task `check_lake` checks the trips in the lake against
   the business requirements, before the consumers' dashboard uses them.

A check that fails stops the pipeline, so that the consumers never see data
that broke an agreement. Each check saves a record of what it found.

The two checks look at the same delivery: the trips of one day. The records of
both checks have the same delivery key, such as `file_date=2025-01-01`. When
the landing check passes and the lake check fails, the fault is in the team's
pipeline, not in the producer's file.

## The team's checks

The team keeps its checks in a module next to its DAG,
[green_trips.py](green_trips.py):

<!-- skip: the file green_trips.py -->
```python
"""The quality checks of the team's daily pipeline of green taxi trips."""

import json
import logging
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

import quollara as qa
from quollara.core.rule import Rule
from quollara.runtimes.polars import PolarsRuntime

LANDING = Path(os.environ.get("TRIPS_LANDING", "landing"))
LAKE = Path(os.environ.get("TRIPS_LAKE", "lake"))
RECORDS = Path(os.environ.get("QUALITY_RECORDS", "records"))

TRIP_COLUMNS = [
    ("VendorID", pa.int32()),
    ("lpep_pickup_datetime", pa.timestamp("us")),
    ("lpep_dropoff_datetime", pa.timestamp("us")),
    ("store_and_fwd_flag", pa.string()),
    ("RatecodeID", pa.int64()),
    ("PULocationID", pa.int32()),
    ("DOLocationID", pa.int32()),
    ("passenger_count", pa.int64()),
    ("trip_distance", pa.float64()),
    ("fare_amount", pa.float64()),
    ("extra", pa.float64()),
    ("mta_tax", pa.float64()),
    ("tip_amount", pa.float64()),
    ("tolls_amount", pa.float64()),
    ("ehail_fee", pa.float64()),
    ("improvement_surcharge", pa.float64()),
    ("total_amount", pa.float64()),
    ("payment_type", pa.int64()),
    ("trip_type", pa.int64()),
    ("congestion_surcharge", pa.float64()),
]
FEE_COLUMN = ("cbd_congestion_fee", pa.float64())
TRIP = [
    "VendorID",
    "lpep_pickup_datetime",
    "lpep_dropoff_datetime",
    "PULocationID",
    "DOLocationID",
]


@dataclass(frozen=True)
class Agreement:
    """What the team agreed with the producer and with the data owner.

    Attributes:
        fee_from: The first day whose file has the column
            ``cbd_congestion_fee``, or None while no file has it.
        passengers_present: The share of trips that must have a passenger
            count.
    """

    fee_from: date | None = None
    passengers_present: float = 0.94


AGREEMENT = Agreement()


def expected_columns(day: date, agreement: Agreement) -> qa.Schema:
    """Returns the columns agreed with the producer for a day's file."""
    if agreement.fee_from is None or day < agreement.fee_from:
        return qa.Schema(TRIP_COLUMNS)
    return qa.Schema([*TRIP_COLUMNS, FEE_COLUMN])


def trip_checks(day: date, agreement: Agreement) -> list[Rule]:
    """Returns the business requirements of a day's trips."""
    start = datetime(day.year, day.month, day.day)
    end = start + timedelta(days=1) - timedelta(microseconds=1)
    checks = [
        qa.rules.Between(
            "lpep_pickup_datetime",
            start,
            end,
            name="trips_of_the_day",
        ),
        qa.rules.Between("fare_amount", 0, None, mostly=0.99),
        qa.rules.NotNull(
            "passenger_count",
            mostly=agreement.passengers_present,
        ),
        qa.rules.Unique(TRIP, name="one_record_per_trip", mostly=0.98),
    ]
    if agreement.fee_from is not None and day >= agreement.fee_from:
        checks.append(qa.rules.InSet("cbd_congestion_fee", [0.0, 0.75]))
    return checks


def landing_suite(day: date, agreement: Agreement = AGREEMENT) -> qa.Suite:
    """Declares the checks of the producer's file of a day, where it lands.

    Args:
        day: The day of the trips in the file.
        agreement: The agreement in force.

    Returns:
        A suite whose delivery is the day's file in the landing folder.
    """
    return qa.Suite(
        "green_trips_landing",
        dataset=qa.sources.Folder(
            LANDING,
            format="parquet",
            layout=qa.layouts.Names(
                "green_trips_{file_date:%Y-%m-%d}.parquet"
            ),
            name="green_trips_landing",
        ),
        delivery=qa.Delivery(
            availability=qa.delivery.FilePartition(file_date=day),
            expected_schema=expected_columns(day, agreement),
        ),
        checks=trip_checks(day, agreement),
    )


def lake_suite(day: date, agreement: Agreement = AGREEMENT) -> qa.Suite:
    """Declares the checks of a day's trips after the pipeline loads them.

    Args:
        day: The day of the trips.
        agreement: The agreement in force.

    Returns:
        A suite whose delivery is the day's partition in the lake.
    """
    return qa.Suite(
        "green_trips_lake",
        dataset=qa.sources.Folder(
            LAKE / "green_trips",
            format="parquet",
            layout=qa.layouts.Hive(file_date=pa.date32()),
            name="green_trips_lake",
        ),
        delivery=qa.Delivery(
            availability=qa.delivery.FilePartition(file_date=day),
        ),
        checks=trip_checks(day, agreement),
    )


def check(suite: qa.Suite, labels: dict[str, str]) -> qa.RunResult:
    """Runs a suite, saves its record, and logs its report.

    Args:
        suite: The suite to run.
        labels: Values that link the run to the task that ran it.

    Returns:
        The run's result.
    """
    result = qa.run(suite, runtime=PolarsRuntime(), labels=labels)
    RECORDS.mkdir(parents=True, exist_ok=True)
    record = RECORDS / f"{result.run_id}.json"
    record.write_text(qa.report.to_json(result), encoding="utf-8")
    logging.getLogger(__name__).info("%s", qa.report.to_text(result))
    return result


def next_step(result: qa.RunResult) -> str:
    """Returns what the task does after a check.

    Returns:
        ``"retry"`` while the delivery is not there or the run could not
        finish, ``"fail"`` when the delivery or its data broke the
        agreement, and ``"continue"`` when the run passed.
    """
    not_there = result.delivery.availability.status is qa.Status.FAILED
    if not_there or result.status is qa.Status.ERROR:
        return "retry"
    return "continue" if result.passed else "fail"


def load(day: date) -> None:
    """Loads a day's file from the landing folder into the lake."""
    rows = pq.read_table(LANDING / f"green_trips_{day:%Y-%m-%d}.parquet")
    partition = LAKE / "green_trips" / f"file_date={day:%Y-%m-%d}"
    partition.mkdir(parents=True, exist_ok=True)
    pq.write_table(rows, partition / "part-0.parquet")


def saved_records() -> list[dict]:
    """Returns every saved run record, in the order the runs started."""
    records = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in RECORDS.glob("*.json")
    ]
    return sorted(records, key=lambda record: record["run"]["started_at"])
```

The module puts each agreement in one place:

- `Agreement` holds the terms that change during the quarter. `AGREEMENT` is
  the agreement on 1 December. The [Handle an incident](incident.md) page
  changes it twice.
- `landing_suite` declares the data contract as the suite's delivery: the
  file of the day must be there, be readable and have the agreed columns. Its
  checks are the business requirements.
- `lake_suite` declares the same business requirements on the trips in the
  lake.
- `check` runs a suite, saves the record of the run, and logs the report.
- `next_step` turns the result into what Airflow does next.

## The DAG

The DAG runs the module's functions, and labels each run with the Airflow
task that ran it:

<!-- skip: needs Airflow -->
```python
"""Checks, loads and checks again the green taxi trips of each day."""

from datetime import date, datetime, timedelta

from airflow.sdk import dag, get_current_context, task
from airflow.sdk.exceptions import AirflowFailException

import quollara as qa

import green_trips


def trips_day() -> date:
    """Returns the day of the trips: the day before the logical date."""
    context = get_current_context()
    return context["logical_date"].date() - timedelta(days=1)


def task_labels() -> dict[str, str]:
    """Returns the labels that link a run to the task attempt that ran it."""
    context = get_current_context()
    return {
        "dag_id": context["dag"].dag_id,
        "task_id": context["ti"].task_id,
        "run_id": context["run_id"],
        "try_number": str(context["ti"].try_number),
    }


def act_on(result: qa.RunResult) -> None:
    """Tries again later, fails the task, or lets the pipeline go on."""
    step = green_trips.next_step(result)
    if step == "retry":
        raise RuntimeError(f"{result.suite}: the delivery is not there yet")
    if step == "fail":
        raise AirflowFailException(
            f"{result.suite}: see the report in the log"
        )


@dag(
    schedule="0 6 * * *",
    start_date=datetime(2024, 12, 2),
    catchup=False,
    tags=["quality"],
)
def green_trips_daily():
    """Checks yesterday's trips where they land, loads them, checks them again."""

    @task(retries=4, retry_delay=timedelta(hours=1))
    def check_landing() -> None:
        suite = green_trips.landing_suite(trips_day())
        act_on(green_trips.check(suite, task_labels()))

    @task
    def load() -> None:
        green_trips.load(trips_day())

    @task
    def check_lake() -> None:
        suite = green_trips.lake_suite(trips_day())
        act_on(green_trips.check(suite, task_labels()))

    check_landing() >> load() >> check_lake()


green_trips_daily()
```

The logical date of a run is the time that it was due, 06:00 UTC, so the run
of 2 January handles the trips of 1 January. The labels name the DAG, the
task, the DAG run and the attempt. Every record keeps them, so a record leads
back to the task that ran it, and the [Report](report.md) can count failures
by task. [Run a suite from Airflow](../scheduled/airflow.md) shows how
to give Quollara an environment of its own when it cannot share Airflow's.

## Replay the quarter

To follow three months in a few seconds, this guide does not wait for
Airflow. [replay.py](replay.py) runs the same functions of the module, in the
same order and with the same labels as the DAG, for one day after another. It
sets the clock to the time when Airflow would have started each attempt, so
each record has the times that it would have had. The producer of
[producer.py](producer.py) writes each file when its plan says.

To run the code of this guide, save `green_trips.py`, `producer.py`,
`replay.py` and `quarter.py` in your working folder. The replay needs the
`time-machine` package, and downloads the trips of each month once.

## A day that goes well

On the morning of 3 December, the DAG handles the trips of 2 December. The
file is there at 05:10, both checks pass, and the trips are in the lake by
06:10.

The team starts from the records that the checks saved in its record folder:

```python
from datetime import date, datetime

import quollara as qa

import green_trips
import replay

replay.dag_run(date(2024, 12, 2))
records = green_trips.saved_records()
for record in records:
    run = record["run"]
    task = run["labels"]["task_id"]
    started = datetime.fromisoformat(run["started_at"])
    print(f"{task:<15}{started:%Y-%m-%d %H:%M}  {run['status']}")
```

```text
check_landing  2024-12-03 06:00  passed
check_lake     2024-12-03 06:10  passed
```

The log of the task `check_landing` holds the report of its run. Anyone in
the team can make the same report again from the run's record. Its checks
show what the trips of 2 December hold:

```python
landed = records[0]
qa.records.validate(landed)
report = qa.report.to_text(landed, width=100)
print(report[report.index("\nChecks\n") + 1 : report.index("\nRun\n")])
```

```text
Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
PASSED   trips_of_the_day                                                  100%       100%         0
         lpep_pickup_datetime is between 2024-12-02 00:00:00 and
         2024-12-02 23:59:59.999999. Rows missing
         lpep_pickup_datetime are skipped.
PASSED   between:fare_amount                                             99.72%      ≥ 99%         5
         fare_amount is at least 0 in at least 99% of present
         values. Rows missing fare_amount are skipped.
         5 of 1816 values are below 0; values range from -17.7 to
         300.0
PASSED   not_null:passenger_count                                        96.97%      ≥ 94%        55
         passenger_count is present in at least 94% of rows
         55 of 1816 rows are missing passenger_count
PASSED   one_record_per_trip                                             99.45%      ≥ 98%        10
         the combination of VendorID, lpep_pickup_datetime,
         lpep_dropoff_datetime, PULocationID and DOLocationID is
         unique in at least 98% of rows. Rows missing any of these
         values are skipped.
         10 of 1816 rows have a duplicate

```

The day passes, but it is not perfect. Five fares are negative, 55 trips have
no passenger count, and 10 trips have a duplicate. Each number is within what
the data owner agreed. The record keeps each number, so the
[Report](report.md) can follow it over the quarter.

## Next

[Handle an incident](incident.md) follows the seven incidents of the quarter
through the loop.
