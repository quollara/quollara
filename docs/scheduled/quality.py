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
