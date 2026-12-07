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
