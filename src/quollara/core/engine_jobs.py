"""The log of the work a run sends to engines, by the engines' own IDs.

The runner opens a log for each run and says which step the run is in. An
engine's adapter, wherever it sends work, calls :func:`sent` with the ID the
engine gave that work, and reads :func:`run_id` to put the run's ID on work
whose options it sets. Outside a run, both do nothing. The log lives in a
context variable, so no runtime or source passes it along, and work sent by
a read that fails is kept.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

from quollara.core.result import EngineJob, Step


class Log:
    """The work sent for one run, in the order sent.

    Attributes:
        run_id: The run's ID.
        step: The step the run is in; work sent now belongs to it.
    """

    def __init__(self, run_id: str) -> None:
        """Opens an empty log for one run, at its read.

        Args:
            run_id: The run's ID.
        """
        self.run_id = run_id
        self.step = Step.READ
        self._jobs: list[EngineJob] = []

    @property
    def jobs(self) -> tuple[EngineJob, ...]:
        """The work sent so far, in the order sent."""
        return tuple(self._jobs)

    def sent(self, job_id: str) -> None:
        """Records one piece of work under the current step."""
        self._jobs.append(EngineJob(self.step, job_id))


_current: ContextVar[Log | None] = ContextVar("quollara_engine_jobs", default=None)


@contextmanager
def recording(run_id: str) -> Generator[Log]:
    """Opens the log for one run, for as long as the context lasts.

    Args:
        run_id: The run's ID.

    Yields:
        The run's log, whose ``step`` the runner sets as the run goes on.
    """
    log = Log(run_id)
    token = _current.set(log)
    try:
        yield log
    finally:
        _current.reset(token)


def sent(job_id: str) -> None:
    """Records work an engine ran for the current run, if there is one.

    Args:
        job_id: The engine's ID for the work.

    Raises:
        TypeError: If the ID is not text.
        ValueError: If the ID is empty.
    """
    log = _current.get()
    if log is not None:
        log.sent(job_id)


def run_id() -> str | None:
    """Returns the ID of the run in progress, or None outside a run."""
    log = _current.get()
    return None if log is None else log.run_id
