"""The quarter of this guide: the runs from December 2024 to February 2025.

Every day the producer delivers the trips of the day before, and the DAG
checks, loads and checks them again. Seven incidents happen on the way;
each is handled in the guide's page "Handle an incident".
"""

from datetime import UTC, date, datetime, time, timedelta

import pyarrow as pa
import pyarrow.parquet as pq

import green_trips
import replay
from green_trips import AGREEMENT, Agreement
from producer import ON_TIME, Plan

FIRST_DAY = date(2024, 12, 1)
LAST_DAY = date(2025, 2, 28)

# The agreement changes twice: the new fee column on 3 January, and fewer
# passenger counts on 6 February.
WITH_FEE = Agreement(fee_from=date(2025, 1, 1))
RELAXED = Agreement(fee_from=date(2025, 1, 1), passengers_present=0.9)

# The producer delivers late, cut short, and the trips of another day.
PLANS = {
    date(2024, 12, 11): Plan(written_at=time(8, 40)),
    date(2024, 12, 18): Plan(cut_short=True, replaced_at=time(10, 30)),
    date(2025, 2, 20): Plan(trips_of=date(2025, 2, 19), replaced_at=time(12)),
}


def utc(*parts: int) -> datetime:
    """Returns a time in UTC."""
    return datetime(*parts, tzinfo=UTC)


# The team clears a failed DAG run after a fix, and Airflow runs it again.
CLEARED = {
    date(2024, 12, 18): utc(2024, 12, 19, 11),
    date(2025, 1, 1): utc(2025, 1, 3, 14, 30),
    date(2025, 1, 2): utc(2025, 1, 3, 14, 30),
    date(2025, 2, 5): utc(2025, 2, 6, 14, 30),
    date(2025, 2, 20): utc(2025, 2, 21, 12, 30),
}
# The scheduler is down on the morning of 21 January; it catches up at 11:00.
CAUGHT_UP = {date(2025, 1, 20): utc(2025, 1, 21, 11)}
# A release of the load task writes each trip twice, until it is fixed.
LOADED_TWICE = [date(2025, 2, 10), date(2025, 2, 11), date(2025, 2, 12)]
LOAD_FIXED = utc(2025, 2, 13, 10)


def agreement(at: datetime) -> Agreement:
    """Returns the agreement in the team's code at a time."""
    if at >= utc(2025, 2, 6, 14):
        return RELAXED
    if at >= utc(2025, 1, 3, 14):
        return WITH_FEE
    return AGREEMENT


def load_twice(day: date) -> None:
    """The faulty release of the load task: it writes each trip twice."""
    green_trips.load(day)
    partition = green_trips.LAKE / "green_trips" / f"file_date={day:%Y-%m-%d}"
    rows = pq.read_table(partition / "part-0.parquet")
    pq.write_table(
        pa.concat_tables([rows, rows]), partition / "part-0.parquet"
    )


def days() -> list[date]:
    """Returns the days of the quarter."""
    count = (LAST_DAY - FIRST_DAY).days + 1
    return [FIRST_DAY + timedelta(days=offset) for offset in range(count)]


def replay_day(day: date) -> None:
    """Runs the DAG for the file of a day, and again after each fix."""
    at = CAUGHT_UP.get(day, replay.logical_date(day))
    plan = PLANS.get(day, ON_TIME)
    load = load_twice if day in LOADED_TWICE else green_trips.load
    replay.dag_run(day, agreement(at), plan, at=at, load=load)
    if day in CLEARED:
        cleared = CLEARED[day]
        replay.dag_run(day, agreement(cleared), plan, at=cleared, try_number=2)
    if day in LOADED_TWICE:
        replay.load_and_check_lake(
            day, agreement(LOAD_FIXED), at=LOAD_FIXED, try_number=2
        )


def replay_quarter() -> None:
    """Runs the DAG for every day of the quarter."""
    for day in days():
        replay_day(day)
