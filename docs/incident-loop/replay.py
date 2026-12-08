"""Runs the DAG green_trips_daily over past days, as Airflow would have.

Each task attempt runs with the clock set to when Airflow would have
started it, so each record has the times it would have had: the check of
the file of 10 December starts at 06:00 UTC on 11 December, its first retry
at 07:00. The tasks decide what to do next with ``green_trips.next_step``,
as in the DAG. Like a run in Airflow, a replayed run returns nothing: it
leaves the records that its checks save, and their reports in the log.
"""

import os
from collections.abc import Callable
from datetime import date, datetime, time, timedelta

import time_machine

import quollara as qa

import green_trips
import producer
from green_trips import AGREEMENT, Agreement
from producer import ON_TIME, Plan

DAG_ID = "green_trips_daily"
RETRIES = 4
RETRY_DELAY = timedelta(hours=1)
TASK_TIME = timedelta(minutes=5)


def logical_date(day: date) -> datetime:
    """Returns the logical date of the DAG run for a day: 06:00 next day."""
    return producer.next_morning(day, time(6))


def labels(task_id: str, day: date, try_number: int) -> dict[str, str]:
    """Returns the labels that the DAG's task gives a run."""
    return {
        "dag_id": DAG_ID,
        "task_id": task_id,
        "run_id": f"scheduled__{logical_date(day).isoformat()}",
        "try_number": str(try_number),
    }


def check_at(
    suite: qa.Suite, task_id: str, day: date, try_number: int, at: datetime
) -> qa.RunResult:
    """Runs one attempt of a check task, with the clock at its start."""
    with time_machine.travel(at, tick=False):
        return green_trips.check(suite, labels(task_id, day, try_number))


def check_landing(
    day: date, agreement: Agreement, plan: Plan, at: datetime, try_number: int
) -> list[qa.RunResult]:
    """Runs the task check_landing, with its retries, as the file arrives."""
    results = []
    for retry in range(RETRIES + 1):
        producer.deliver(day, plan, by=at)
        suite = green_trips.landing_suite(day, agreement)
        result = check_at(suite, "check_landing", day, try_number + retry, at)
        results.append(result)
        if green_trips.next_step(result) != "retry":
            break
        at += RETRY_DELAY
    return results


def load_and_check_lake(
    day: date,
    agreement: Agreement = AGREEMENT,
    *,
    at: datetime,
    try_number: int = 1,
    load: Callable[[date], None] = green_trips.load,
) -> None:
    """Runs the tasks load and check_lake, as when they are cleared."""
    with time_machine.travel(at, tick=False):
        load(day)
    date_lake_files(day, at)
    suite = green_trips.lake_suite(day, agreement)
    check_at(suite, "check_lake", day, try_number, at + TASK_TIME)


def date_lake_files(day: date, at: datetime) -> None:
    """Dates the files of a day's partition in the lake at a replayed time.

    The clock is set back in time, but the file system dates a file with the
    time it is really written. As ``producer.write`` does for the landing
    file, this gives the lake's files the time the load would have written
    them.
    """
    partition = green_trips.LAKE / "green_trips" / f"file_date={day:%Y-%m-%d}"
    for path in partition.glob("*.parquet"):
        os.utime(path, (at.timestamp(), at.timestamp()))


def dag_run(
    day: date,
    agreement: Agreement = AGREEMENT,
    plan: Plan = ON_TIME,
    *,
    at: datetime | None = None,
    try_number: int = 1,
    load: Callable[[date], None] = green_trips.load,
) -> None:
    """Runs the DAG for the file of a day, or clears it and runs it again.

    Args:
        day: The day of the trips.
        agreement: The agreement in the team's code at the time.
        plan: How the producer delivers the file.
        at: When the run starts; by default its logical date.
        try_number: The try of the first attempt; a cleared task counts on.
        load: The task that loads the file into the lake.
    """
    results = check_landing(
        day, agreement, plan, at or logical_date(day), try_number
    )
    landed = results[-1]
    if green_trips.next_step(landed) != "continue":
        return
    started = landed.finished_at + TASK_TIME
    load_and_check_lake(day, agreement, at=started, load=load)
