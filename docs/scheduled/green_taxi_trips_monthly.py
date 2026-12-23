"""Checks the green taxi trip file of each month when it is due."""

import os
from datetime import datetime, timedelta

from airflow.sdk import dag, task
from airflow.sdk.exceptions import AirflowFailException

# The Python of the environment that Quollara is installed in.
QUOLLARA_PYTHON = os.environ.get("QUOLLARA_PYTHON", "/opt/quollara/bin/python")


@dag(
    schedule="0 6 5 * *",
    start_date=datetime(2024, 11, 5),
    end_date=datetime(2025, 1, 6),
    catchup=True,
    tags=["quality"],
)
def green_taxi_trips_monthly():
    """Checks last month's file at 06:00 UTC on the 5th of each month."""

    @task.external_python(
        python=QUOLLARA_PYTHON,
        expect_airflow=False,
        retries=4,
        retry_delay=timedelta(hours=6),
    )
    def check_trips(due: str, labels: dict[str, str]) -> bool:
        """Checks the file, and tries again later while it is not there."""
        from datetime import date

        import green_taxi_trips
        import quality

        month = green_taxi_trips.month_due(date.fromisoformat(due))
        result = quality.run_and_save(green_taxi_trips.suite(month), labels)
        return quality.is_usable(result)

    @task
    def require_usable(usable: bool) -> None:
        """Stops the pipeline when the data broke its contract or a check."""
        if not usable:
            raise AirflowFailException("The report of check_trips says why.")

    usable = check_trips(
        due="{{ ds }}",
        labels={
            "airflow_run_id": "{{ run_id }}",
            "attempt": "{{ ti.try_number }}",
        },
    )
    require_usable(usable)


green_taxi_trips_monthly()
