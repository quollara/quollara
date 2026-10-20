"""Exceptions raised by Quollara."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from quollara.core.result import RunResult


class QuollaraError(Exception):
    """Base class for every error raised by Quollara."""


class SuiteDefinitionError(QuollaraError):
    """A suite is defined incorrectly, for example with duplicate check IDs."""


class SourceError(QuollaraError):
    """A dataset could not be read."""


class ExportError(QuollaraError):
    """Failing rows could not be kept by their destination.

    Destinations describe the problem; the runner adds the location.
    """


class ExecutionError(QuollaraError):
    """A runtime failed as a whole, rather than for individual metrics."""


class IRTypeError(QuollaraError):
    """An IR expression does not type-check against a dataset's schema.

    The message describes the problem in terms of the expression as the user
    wrote it, for example ``~ expects a boolean, but col('quantity') is int64``.
    """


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
