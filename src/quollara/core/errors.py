"""Exceptions raised by Quollara."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from quollara.core.results import RunResult


class QuollaraError(Exception):
    """Base class for every error raised by Quollara."""


class SourceError(QuollaraError):
    """A dataset could not be read."""


class ExecutionError(QuollaraError):
    """A runtime failed as a whole, rather than for individual metrics."""


class ChecksFailedError(QuollaraError):
    """A run did not pass: at least one check failed or errored.

    Raised by ``RunResult.raise_for_failures()``, which lets a script or an
    orchestrator task fail when data quality checks do not pass.

    Attributes:
        result: The run result that did not pass.
    """

    def __init__(self, message: str, result: RunResult) -> None:
        """Initializes the error.

        Args:
            message: A summary naming the checks that did not pass.
            result: The run result that did not pass.
        """
        super().__init__(message)
        self.result = result
