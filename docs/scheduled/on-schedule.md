# Check a delivery on schedule

<!-- live -->

A producer agrees to deliver each month's file by a date. A scheduled DAG
checks the delivery when it is due. Quollara looks once in each run: it says
whether the file is there and, if it is, whether the data passes the checks.
Waiting, retries and the deadline are Airflow's. This page checks a monthly
trip file with Airflow 3.4. The task tries again while the file has not
arrived, and fails at once when the data breaks a check, because the same
data fails again. Each attempt leaves a record under the same delivery.

## Before you start

Install Quollara in the environment where Airflow runs its tasks, with pip or
uv:

```bash
pip install quollara
uv add quollara
```

In this example, the producer delivers a trip file of New York's green taxis
for each month into a landing folder. To follow it, download the files of
October and November 2024 from the New York City Taxi and Limousine
Commission (TLC). December's file arrives late, later on this page.

```python
from pathlib import Path
from urllib.request import urlretrieve

TLC = "https://d37ci6vzurychx.cloudfront.net/trip-data"

landing = Path("landing")
landing.mkdir(exist_ok=True)
for month in ("2024-10", "2024-11"):
    name = f"green_tripdata_{month}.parquet"
    urlretrieve(f"{TLC}/{name}", landing / name)
print(sorted(path.name for path in landing.iterdir()))
```

```text
['green_tripdata_2024-10.parquet', 'green_tripdata_2024-11.parquet']
```

## Write the checks in a module

This page uses the module of [Run a suite from a DAG](run-from-a-dag.md),
`dags/quality_checks.py`, in Airflow's `dags` folder. `check_month` runs the
suite of one month, saves the record, and logs the report.

```python
"""Checks the green taxi trip file that the producer delivers each month."""

import logging
import os
from datetime import date
from pathlib import Path

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

LANDING = Path(os.environ.get("TRIPS_LANDING", "landing"))
RECORDS = Path(os.environ.get("QUALITY_RECORDS", "records"))


def trips_suite(month: date) -> qa.Suite:
    """Declares the checks of one month's trip file.

    Args:
        month: The first day of the month that the file is for.

    Returns:
        A suite whose delivery is that month's file in the landing folder.
    """
    return qa.Suite(
        "green_taxi_trips",
        dataset=qa.sources.Folder(
            LANDING,
            format="parquet",
            layout=qa.layouts.Names("green_tripdata_{month:%Y-%m}.parquet"),
            name="green_taxi_trips",
        ),
        delivery=qa.Delivery(
            availability=qa.delivery.FilePartition(month=month),
        ),
        checks=[
            qa.rules.NotNull("lpep_pickup_datetime"),
            qa.rules.ColumnsAscending([
                "lpep_pickup_datetime",
                "lpep_dropoff_datetime",
            ]),
        ],
    )


def check_month(month: date, labels: dict[str, str]) -> qa.RunResult:
    """Checks one month's file, saves the record, and logs the report.

    Args:
        month: The first day of the month that the file is for.
        labels: Values that link the run to the task that ran it.

    Returns:
        The run's result.
    """
    result = qa.run(trips_suite(month), runtime=PolarsRuntime(), labels=labels)
    RECORDS.mkdir(parents=True, exist_ok=True)
    record = RECORDS / f"{result.run_id}.json"
    record.write_text(qa.report.to_json(result), encoding="utf-8")
    logging.getLogger(__name__).info("%s", qa.report.to_text(result))
    return result
```

## Write the DAG

Write the DAG in `dags/green_taxi_trips_monthly.py`. The task decides what
Airflow does after each attempt: try again later, fail, or finish.

<!-- skip: needs Airflow -->
```python
from datetime import date, datetime, timedelta

from airflow.sdk import dag, get_current_context, task
from airflow.sdk.exceptions import AirflowFailException

import quollara as qa
from quality_checks import check_month


def previous_month(day: date) -> date:
    """Returns the first day of the month before the one that holds day."""
    return (day.replace(day=1) - timedelta(days=1)).replace(day=1)


@dag(
    schedule="0 6 5 * *",
    start_date=datetime(2024, 11, 5),
    end_date=datetime(2025, 1, 6),
    catchup=True,
    tags=["quality"],
)
def green_taxi_trips_monthly():
    """Checks last month's green taxi trip file on the 5th of each month."""

    @task(retries=4, retry_delay=timedelta(hours=6))
    def check_trips() -> None:
        """Tries again while the file has not arrived; fails on a broken check."""
        context = get_current_context()
        month = previous_month(context["logical_date"].date())
        result = check_month(
            month,
            labels={
                "airflow_run_id": context["run_id"],
                "attempt": str(context["ti"].try_number),
            },
        )
        not_there = result.delivery.availability.status is qa.Status.FAILED
        if not_there or result.status is qa.Status.ERROR:
            raise RuntimeError(
                f"The {month:%Y-%m} file could not be checked yet."
            )
        try:
            result.raise_for_failures()
        except qa.ChecksFailedError as failure:
            raise AirflowFailException(str(failure)) from failure

    check_trips()


green_taxi_trips_monthly()
```

The DAG runs at 06:00 UTC on the 5th of each month, when the producer agreed
to have delivered the file of the month before. The logical date of a run is
the time that it was due, so `previous_month` gives the month of the file.
`start_date`, `end_date` and `catchup=True` make Airflow run the three past
dates, for the months October to December 2024. For your own deliveries, set
`start_date`, and leave out `end_date` and `catchup`.

After each attempt, the task does one of three things:

| What the run found | What the task does | What Airflow does |
| --- | --- | --- |
| The file is not there, or the run could not finish, such as when a folder cannot be read. | Raises `RuntimeError`. | Tries again after `retry_delay`, up to `retries` times, then fails the task. |
| The data breaks a check. | Raises `AirflowFailException`. | Fails the task at once, without a retry. |
| The data passes. | Returns. | Marks the task as passed. |

The retries set the deadline. Here Airflow tries 4 more times, 6 hours apart,
so the task fails when the file is not there 24 hours after it was due.
After the producer sends a fixed file, check it again, such as with the DAG
of [Run a suite from a DAG](run-from-a-dag.md).

## Watch the runs

Turn the DAG on in Airflow, and select **Runs**. Each run is named by the
date when it was due, and checks the month before: the run of 5 January 2025
checks December's file. In this example, October passed, November failed on
its first attempt, and December passed on its second attempt, after its file
arrived late.

![The runs of green_taxi_trips_monthly: the runs of 5 November and 5 January passed, the run of 5 December failed](../assets/screenshots/airflow/monthly-runs.png)

Select the run of 5 January 2025, then its task. **Task Tries** lists each
attempt. Select the first attempt to see its log: the report says that the
delivery failed with `file_missing`, and that no check ran.

![The first attempt of December's check: the delivery failed with file_missing](../assets/screenshots/airflow/monthly-attempt.png)

To see the retry when you follow the example, deliver December's file after
its first attempt fails:

```python
name = "green_tripdata_2024-12.parquet"
urlretrieve(f"{TLC}/{name}", landing / name)
```

For these screenshots, the retry delay was 1 minute, not 6 hours.

## What the records show

Each attempt leaves its own record, with its own run ID and the ID of its
DAG run. The attempts of one month share the delivery key, so the records
show how many attempts each delivery took and why each one failed. Here are
the records of the runs above, in Airflow's records folder:

<!-- skip: needs the records of Airflow's runs -->
```python
import json

runs = [
    json.loads(path.read_text(encoding="utf-8"))
    for path in RECORDS.glob("*.json")
]
for record in sorted(
    runs,
    key=lambda record: (
        record["run"]["delivery_key"],
        record["run"]["labels"]["attempt"],
    ),
):
    run = record["run"]
    print(run["delivery_key"])
    print(f"  Attempt:         {run['labels']['attempt']}")
    print(f"  Airflow run ID:  {run['labels']['airflow_run_id']}")
    print(f"  Status:          {run['status']}")
    print(f"  Delivery:        {run['delivery_status']}")
    for step in record["delivery_steps"]:
        if step["reason"] is not None:
            print(f"  Reason:          {step['reason']}")
```

```text
month=2024-10-01
  Attempt:         1
  Airflow run ID:  scheduled__2024-11-05T06:00:00+00:00
  Status:          passed
  Delivery:        passed
month=2024-11-01
  Attempt:         1
  Airflow run ID:  scheduled__2024-12-05T06:00:00+00:00
  Status:          failed
  Delivery:        passed
month=2024-12-01
  Attempt:         1
  Airflow run ID:  scheduled__2025-01-05T06:00:00+00:00
  Status:          failed
  Delivery:        failed
  Reason:          file_missing
month=2024-12-01
  Attempt:         2
  Airflow run ID:  scheduled__2025-01-05T06:00:00+00:00
  Status:          passed
  Delivery:        passed
```

December's first attempt failed its delivery with `file_missing`, so the
task tried again. November's file was there, so its failure came from a
check, and the task failed at once.

To measure on-time delivery, join these records to the dates when each
delivery was due, and find the first attempt that passed. See
[Measure delivery SLOs](../analysis.md), and [Record tables](../record-tables.md)
to load the records into tables.
