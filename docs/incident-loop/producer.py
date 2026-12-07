"""The producer of this guide: real trips, delivered on a simulated schedule.

The NYC Taxi and Limousine Commission publishes the green taxi trips of a
month in one file. This producer cuts each month into one file a day, by
pickup date, and writes a day's file into the landing folder as its plan
says: on time, late, cut short, or with another day's trips.
"""

import io
import os
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from pathlib import Path
from urllib.request import urlopen

import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq

TLC = "https://d37ci6vzurychx.cloudfront.net/trip-data"
LANDING = Path(os.environ.get("TRIPS_LANDING", "landing"))


@dataclass(frozen=True)
class Plan:
    """How the producer delivers the file of one day.

    Attributes:
        written_at: When the producer writes the file, on the next day, in
            UTC.
        cut_short: The file ends before its last part, so it cannot be read.
        trips_of: Another day whose trips the file holds.
        replaced_at: When the producer replaces the file with the right one,
            on the next day, in UTC; None if it never does.
    """

    written_at: time = time(5, 10)
    cut_short: bool = False
    trips_of: date | None = None
    replaced_at: time | None = None


ON_TIME = Plan()


@cache
def month_of_trips(month: date) -> pl.DataFrame:
    """Returns the trips the commission published for a month."""
    url = f"{TLC}/green_tripdata_{month:%Y-%m}.parquet"
    with urlopen(url) as response:
        return pl.read_parquet(io.BytesIO(response.read()))


def trips_of(day: date) -> pa.Table:
    """Returns the trips picked up on a day."""
    month = month_of_trips(day.replace(day=1))
    picked_up = pl.col("lpep_pickup_datetime").dt.date() == day
    return month.filter(picked_up).to_arrow()


def next_morning(day: date, at: time) -> datetime:
    """Returns a time of the morning after a day, in UTC."""
    return datetime.combine(day + timedelta(days=1), at, tzinfo=UTC)


def write(
    day: date, trips: pa.Table, at: datetime, *, cut_short: bool
) -> None:
    """Writes the file of a day into the landing folder, written at a time."""
    buffer = io.BytesIO()
    pq.write_table(trips, buffer)
    data = buffer.getvalue()
    LANDING.mkdir(parents=True, exist_ok=True)
    path = LANDING / f"green_trips_{day:%Y-%m-%d}.parquet"
    path.write_bytes(data[: len(data) // 2] if cut_short else data)
    os.utime(path, (at.timestamp(), at.timestamp()))


def deliver(day: date, plan: Plan, by: datetime) -> None:
    """Writes the file of a day as the producer would have written it by then.

    Args:
        day: The day of the trips.
        plan: How the producer delivers the file.
        by: The time to deliver up to.
    """
    if (
        plan.replaced_at is not None
        and next_morning(day, plan.replaced_at) <= by
    ):
        write(
            day,
            trips_of(day),
            next_morning(day, plan.replaced_at),
            cut_short=False,
        )
    elif next_morning(day, plan.written_at) <= by:
        trips = trips_of(plan.trips_of or day)
        at = next_morning(day, plan.written_at)
        write(day, trips, at, cut_short=plan.cut_short)
