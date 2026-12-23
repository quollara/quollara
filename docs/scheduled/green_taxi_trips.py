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
