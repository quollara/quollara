"""Exceptions raised by Quollara."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from quollara.core.result import RunResult


class QuollaraError(Exception):
    """Base class for every error raised by Quollara."""


class SuiteDefinitionError(QuollaraError):
    """A suite is defined incorrectly, for example with duplicate check IDs."""


class MissingDependencyError(QuollaraError, ImportError):
    """A source needs an optional install that is missing.

    Raised when the source is declared, before anything runs. The message
    names the install that provides it, for example
    ``pip install 'quollara[bigquery]'``. It is also an ``ImportError``.
    """


class SourceError(QuollaraError):
    """A dataset could not be read."""


class UnsupportedDatasetError(QuollaraError):
    """A runtime cannot read a dataset in any way the dataset offers.

    Raised by ``Runtime.bind`` before anything is read. A run reports it as
    an ``ERROR`` for every check, with the message.
    """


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
    """A run did not pass: a check or a run operation failed.

    Raised by ``RunResult.raise_for_failures()``, which lets a script or an
    orchestrator task fail when checks, execution, or a requested export fail.

    Attributes:
        result: The run result that did not pass.
    """

    def __init__(self, message: str, result: RunResult) -> None:
        """Initializes the error.

        Args:
            message: A summary naming failed checks and run-level errors.
            result: The run result that did not pass.
        """
        super().__init__(message)
        self.result = result
