# Run a suite from Airflow

<!-- live -->

A pipeline checks its data before the steps that use it. In Apache Airflow,
a task runs the suite, saves the record of the run, and stops the pipeline
when the data is not usable. This page checks the trip file that a producer
delivers each month. The task tries again while the file is late, and a file
that breaks its contract or a check stops the pipeline at once.

Quollara decides whether the delivery arrived and whether its data meets the
requirements. Airflow decides when to look, how often to try again and what
runs next. This page explains Quollara's side and links to Airflow's
documentation for the rest. The example runs on Airflow 3.4.

## Install Quollara in its own environment

Airflow pins the versions of many Python packages, and Quollara can need newer
ones. Install Quollara in a virtual environment of its own on the machines
that run your tasks, so that neither limits the other:

```bash
python3.12 -m venv /opt/quollara
/opt/quollara/bin/pip install quollara
```

A task then runs in that environment with the decorator
`@task.external_python`. Airflow's guide to
[the ExternalPythonOperator](https://airflow.apache.org/docs/apache-airflow/stable/best-practices.html#using-externalpythonoperator)
explains how it works and how it compares with the other ways to separate
dependencies.

## The files of the example

Save three files in Airflow's `dags` folder. Only the DAG depends on Airflow,
so you can run and test the other two without it.

| File | What it holds |
| --- | --- |
| [green_taxi_trips.py](green_taxi_trips.py) | What the team expects of the data |
| [quality.py](quality.py) | How to run any suite, keep its record and act on its result |
| [green_taxi_trips_monthly.py](green_taxi_trips_monthly.py) | The DAG, which says when to check and what happens next |

## Declare what you expect

The first file declares the dataset, the checks, the delivery and the suite
that puts them together. The team changes this file when an agreement changes.

<!-- skip: the file green_taxi_trips.py -->
```python
"""What the team expects of the green taxi trip file of each month."""

import os
from datetime import date, timedelta

import quollara as qa

# Where the data lives.
TRIPS = qa.sources.Folder(
    os.environ.get("TRIPS_LANDING", "landing"),
    format="parquet",
    layout=qa.layouts.Names("green_tripdata_{month:%Y-%m}.parquet"),
    name="green_taxi_trips",
)

# What the data owner requires of the data.
CHECKS = [
    qa.rules.NotNull("lpep_pickup_datetime"),
    qa.rules.ColumnsAscending([
        "lpep_pickup_datetime",
        "lpep_dropoff_datetime",
    ]),
]


def month_due(on: date) -> date:
    """Returns the month whose file is due on a day, the month before it."""
    return (on.replace(day=1) - timedelta(days=1)).replace(day=1)


def delivery(month: date) -> qa.Delivery:
    """Returns what the producer agreed to deliver for a month."""
    return qa.Delivery(
        availability=qa.delivery.FilePartition(month=month),
        min_rows=10_000,
    )


def suite(month: date) -> qa.Suite:
    """Returns the suite that checks the file of a month."""
    return qa.Suite(
        "green_taxi_trips",
        dataset=TRIPS,
        delivery=delivery(month),
        checks=CHECKS,
    )
```

The delivery is the contract with the producer, and the checks are the
requirements of the data owner. The dataset and the checks are the same every
month, so they are constants. The delivery and the suite depend on the month,
so they are functions. [Deliveries](../deliveries/README.md) and
[Rules](../rules/README.md) show what else you can declare.

## Run the suite and keep the record

The second file holds what every pipeline does with a suite, so your other
datasets can use it as it is.

<!-- skip: the file quality.py -->
```python
"""Runs a suite as a step of a pipeline, and keeps the record of the run."""

import os
from pathlib import Path

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

RECORDS = Path(os.environ.get("QUALITY_RECORDS", "records"))


def run_and_save(suite: qa.Suite, labels: dict[str, str]) -> qa.RunResult:
    """Runs a suite, saves the record of the run, and prints its report.

    Args:
        suite: The suite to run.
        labels: Values that link the record to the task that ran the suite.

    Returns:
        The result of the run.
    """
    result = qa.run(suite, runtime=PolarsRuntime(), labels=labels)
    RECORDS.mkdir(parents=True, exist_ok=True)
    record = RECORDS / f"{result.run_id}.json"
    record.write_text(qa.report.to_json(result), encoding="utf-8")
    print(qa.report.to_text(result))
    return result


def is_usable(result: qa.RunResult) -> bool:
    """Returns whether the pipeline may use the data that a run checked.

    Args:
        result: The result of a run whose suite has a delivery.

    Raises:
        RuntimeError: If the delivery is not there or the run could not
            finish, so there is no answer yet and a later run may give one.
    """
    availability = result.delivery.availability.status
    if availability is qa.Status.FAILED:
        raise RuntimeError(f"{result.delivery.key} is not there yet")
    if result.status is qa.Status.ERROR:
        raise RuntimeError(f"{result.delivery.key} could not be checked")
    return result.passed
```

`run_and_save` saves the record before anything can fail the task, so a failed
task always leaves its evidence. Set `QUALITY_RECORDS` to durable storage that
your team keeps.

`is_usable` tells two situations apart. If the file is not there, a later run
can succeed, so the function raises an error and Airflow tries again. If the
file is there and breaks its contract or a check, the same file would fail
again, so the function returns `False`.

## Try it without Airflow

Download the files of October and November 2024 from the New York City Taxi
and Limousine Commission (TLC) into the landing folder:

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

Run the suite on three months. Each run prints its report and saves its record,
and so does the run of December, whose file is not in the folder.

```python
from datetime import date

import green_taxi_trips
import quality

october, november, december = [
    quality.run_and_save(green_taxi_trips.suite(month), labels={})
    for month in (date(2024, 10, 1), date(2024, 11, 1), date(2024, 12, 1))
]
```

The first two runs give an answer:

```python
for result in (october, november):
    print(result.delivery.key)
    print(f"  Delivery:  {result.delivery.status.value}")
    for check in result.checks:
        print(f"  Check:     {check.status.value}, {check.message}")
    print(f"  Usable:    {quality.is_usable(result)}")
```

```text
month=2024-10-01
  Delivery:  passed
  Check:     passed, 0 of 56147 rows are missing lpep_pickup_datetime
  Check:     passed, 0 of 56147 rows are out of order
  Usable:    True
month=2024-11-01
  Delivery:  passed
  Check:     passed, 0 of 52222 rows are missing lpep_pickup_datetime
  Check:     failed, 2 of 52222 rows are out of order
  Usable:    False
```

November's file arrived as agreed, and two of its trips end before they start.
There is no answer for December yet:

```python
try:
    quality.is_usable(december)
except RuntimeError as error:
    print(f"Not decided:  {error}")
```

```text
Not decided:  month=2024-12-01 is not there yet
```

## Write the DAG

The DAG checks the file first, and the steps that use the trips come last.
Between them, a task stops the pipeline if the trips are not usable.

| Task | What it does | Where it runs |
| --- | --- | --- |
| `check_trips` | Runs the suite and returns whether the trips are usable | Quollara's environment |
| `stop_if_not_usable` | Fails if the answer is no | Airflow's environment |
| `publish_trips` | Stands for the steps of your pipeline that use the trips | Airflow's environment |

The check and the stop are two tasks because a late file and a bad file need
different reactions. A late file can still arrive, so `check_trips` fails and
Airflow tries it again. A bad file stays bad, so `check_trips` succeeds with
the answer `False`, and `stop_if_not_usable` fails without another try.

| The file | `check_trips` | `stop_if_not_usable` | `publish_trips` |
| --- | --- | --- | --- |
| Usable | Succeeds with `True` | Succeeds | Runs |
| Breaks its contract or a check | Succeeds with `False` | Fails at once | Does not run |
| Not there yet | Fails, and tries again later | Waits for an answer | Waits |

A run that could not finish, such as when the folder cannot be read, also has
no answer, so it is tried again like a late file.

<!-- skip: the file green_taxi_trips_monthly.py -->
```python
"""Checks the green taxi trip file of each month before the trips are used."""

import os
from datetime import datetime, timedelta

from airflow.sdk import dag, task
from airflow.sdk.exceptions import AirflowFailException

# The Python of the environment that Quollara is installed in.
QUOLLARA_PYTHON = os.environ.get("QUOLLARA_PYTHON", "/opt/quollara/bin/python")


@dag(
    # The file of a month is due on the 5th of the next month, at 06:00 UTC.
    schedule="0 6 5 * *",
    # The example checks three past months.
    start_date=datetime(2024, 11, 5),
    end_date=datetime(2025, 1, 6),
    catchup=True,
    tags=["quality"],
)
def green_taxi_trips_monthly():
    """Publishes last month's trips once their file is usable."""

    @task.external_python(
        python=QUOLLARA_PYTHON,
        expect_airflow=False,
        retries=4,
        retry_delay=timedelta(hours=6),
    )
    def check_trips(due: str, labels: dict[str, str]) -> bool:
        """Returns whether the trips are usable, or fails if it is unknown."""
        from datetime import date

        import green_taxi_trips
        import quality

        month = green_taxi_trips.month_due(date.fromisoformat(due))
        result = quality.run_and_save(green_taxi_trips.suite(month), labels)
        return quality.is_usable(result)

    @task
    def stop_if_not_usable(usable: bool) -> None:
        """Fails at once if the trips are not usable."""
        if not usable:
            raise AirflowFailException("The report of check_trips says why.")

    @task
    def publish_trips() -> None:
        """Stands for the steps of your pipeline that use the trips."""

    usable = check_trips(
        due="{{ ds }}",
        labels={
            "airflow_run_id": "{{ run_id }}",
            "attempt": "{{ ti.try_number }}",
        },
    )
    stop_if_not_usable(usable) >> publish_trips()


green_taxi_trips_monthly()
```

The last lines connect the tasks. Airflow fills in the values in double braces
when a task runs. `due` is the date when the file was due, and the labels link
each record to the DAG run and the attempt that made it.

`check_trips` imports what it needs inside the function, because Airflow's own
environment reads this file and does not have Quollara.

The retries set how long the pipeline waits for a late file. With 4 retries,
6 hours apart, it gives up 24 hours after the file was due. Airflow's
documentation explains
[retries](https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/tasks.html#retry-policies)
and
[schedules and catchup](https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/dag-run.html#catchup).
For your own deliveries, set `start_date`, and leave out `end_date` and
`catchup`.

## Read the result in Airflow

Each DAG run is named by the date when it was due, and checks the month
before. The run of 5 December 2024 checked November's file. `check_trips`
found the broken check, `stop_if_not_usable` failed, and `publish_trips` did
not run. The run of 5 January 2025 passed on its second attempt, after
December's file arrived late. The retry delay was 45 seconds for these screenshots.

![The runs of green_taxi_trips_monthly, where stop_if_not_usable failed in the run of 5 December and publish_trips did not run](../assets/screenshots/airflow/monthly-runs.png)

The log of `check_trips` holds the report, which says what broke and how many
rows. Its last line is the answer that `stop_if_not_usable` acts on.

![The log of check_trips for November's file, with the failed check and the returned value False](../assets/screenshots/airflow/check-log.png)

## Find the record of a task

Every attempt leaves its own record, and the attempts at one month share its
delivery key. These are the records of the runs above:

<!-- skip: needs the records of Airflow's runs -->
```python
import json

records = [
    json.loads(path.read_text(encoding="utf-8"))
    for path in quality.RECORDS.glob("*.json")
]
for record in sorted(
    records,
    key=lambda item: (
        item["run"]["delivery_key"],
        item["run"]["started_at"],
    ),
):
    run = record["run"]
    print(run["delivery_key"])
    print(f"  Airflow run ID:  {run['labels']['airflow_run_id']}")
    print(f"  Attempt:         {run['labels']['attempt']}")
    print(f"  Status:          {run['status']}")
    for step in record["delivery_steps"]:
        if step["reason"] is not None:
            print(f"  Reason:          {step['reason']}")
```

```text
month=2024-10-01
  Airflow run ID:  scheduled__2024-11-05T06:00:00+00:00
  Attempt:         1
  Status:          passed
month=2024-11-01
  Airflow run ID:  scheduled__2024-12-05T06:00:00+00:00
  Attempt:         1
  Status:          failed
month=2024-12-01
  Airflow run ID:  scheduled__2025-01-05T06:00:00+00:00
  Attempt:         1
  Status:          failed
  Reason:          file_missing
month=2024-12-01
  Airflow run ID:  scheduled__2025-01-05T06:00:00+00:00
  Attempt:         2
  Status:          passed
```

The records show how many attempts each delivery took and why an attempt
failed. After the producer sends a corrected file,
[run the tasks of that DAG run again](https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/dag-run.html#re-run-tasks),
and the new record joins the others under the same delivery key.

Reports and records show the labels, so use identifiers that your team can
share, not secrets. [Record tables](../record-tables.md) loads the records
into tables, and [Report](../incident-loop/report.md) uses them to measure
whether deliveries arrive on time.
