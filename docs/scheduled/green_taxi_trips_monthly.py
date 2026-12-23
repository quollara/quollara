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
