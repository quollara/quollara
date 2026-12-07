# Run a suite from a DAG

<!-- live -->

An orchestrator, such as Apache Airflow, runs your checks as a task of a
pipeline. The task runs a suite, saves the record, and fails when the data
breaks a check, so that the steps after it do not use the data. This page
checks one month's trip file in a DAG that you trigger by hand, with the
month as a parameter. It uses Airflow 3.4. To check each delivery when it is
due, see [Check a delivery on schedule](on-schedule.md).

## Before you start

Install Quollara in the environment where Airflow runs its tasks, with pip or
uv:

```bash
pip install quollara
uv add quollara
```

In this example, the producer delivers a trip file of New York's green taxis
for each month into a landing folder. To follow it, download two months of
files from the New York City Taxi and Limousine Commission (TLC):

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

Put the suite and the task's work in a module in Airflow's `dags` folder,
such as `dags/quality_checks.py`. Airflow can import it from every DAG in the
folder.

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

`check_month` saves the record before the task decides anything, so a failed
task always leaves its evidence. Set `QUALITY_RECORDS` to durable storage
that your team keeps, and `TRIPS_LANDING` to the landing folder. The report
goes to the task's log in Airflow.

## Write the DAG

Write the DAG in `dags/green_taxi_trips_check.py`. A parameter gives the
month to check, and Airflow shows it in the form that triggers a run.

<!-- skip: needs Airflow -->
```python
from datetime import date

from airflow.sdk import Param, dag, task

from quality_checks import check_month


@dag(
    schedule=None,
    params={
        "month": Param(
            "2024-10",
            type="string",
            pattern=r"^\d{4}-\d{2}$",
            title="Month",
            description="The month of the trip file to check, as YYYY-MM.",
        ),
    },
    tags=["quality"],
)
def green_taxi_trips_check():
    """Checks one month's green taxi trip file, on demand."""

    @task
    def check_trips(month: str, run_id: str) -> None:
        """Fails the task when the file breaks a check."""
        result = check_month(
            date.fromisoformat(f"{month}-01"),
            labels={"airflow_run_id": run_id},
        )
        result.raise_for_failures()

    check_trips(month="{{ params.month }}", run_id="{{ run_id }}")


green_taxi_trips_check()
```

`schedule=None` runs the DAG only when you trigger it. Airflow fills in
`{{ params.month }}` and `{{ run_id }}` when the task runs. The pattern
refuses a month that is not written as `YYYY-MM` before the run starts.

`raise_for_failures` raises `qa.ChecksFailedError` when the delivery fails,
the run has an error, or a check of `error` severity fails, which fails the
task. A check of `warning` severity that fails gives the run the status
`warned`, which does not raise, so the task continues.

## Trigger a run

1. In Airflow, open the DAG `green_taxi_trips_check`, and turn it on with the
   switch at the top right.
2. Select **Trigger**. The form shows the parameter **Month**.
3. Enter the month, such as `2024-11`, and select **Trigger**.

![The form that triggers green_taxi_trips_check, with the month 2024-11](../assets/screenshots/airflow/trigger-form.png)

## Read the result in Airflow

Select **Runs** to see each run with its state and its month. Here
October's run passed and November's run failed. The grid on the left shows
the same runs, one column for each.

![The runs of green_taxi_trips_check: November failed and October passed](../assets/screenshots/airflow/check-runs.png)

Select the failed run, then its task, to see the task's log. The log holds
the report of the run: the check that failed, how many rows broke it, and the
Airflow run ID in the record's labels. After the report, the task fails with
`ChecksFailedError`.

![The log of the failed task: the report's checks, then ChecksFailedError](../assets/screenshots/airflow/check-log.png)

## Find the record of a run

Each task leaves a record in the records folder, with the ID of its DAG run
as a label. To find the record of a task, look for its run ID. Here are the
records of the two runs above, in Airflow's records folder:

<!-- skip: needs the records of Airflow's runs -->
```python
import json

runs = [
    json.loads(path.read_text(encoding="utf-8"))["run"]
    for path in RECORDS.glob("*.json")
]
for run in sorted(runs, key=lambda run: run["delivery_key"]):
    print(run["delivery_key"])
    print(f"  Status:          {run['status']}")
    print(f"  Airflow run ID:  {run['labels']['airflow_run_id']}")
```

```text
month=2024-10-01
  Status:          passed
  Airflow run ID:  manual__2026-12-07T04:15:43.531706+00:00
month=2024-11-01
  Status:          failed
  Airflow run ID:  manual__2026-12-07T04:15:50.182816+00:00
```

Labels take text keys and text values. Reports and records show them, so use
identifiers that your team can share, not secrets. To load the records into
tables, see [Record tables](../record-tables.md).
