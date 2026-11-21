"""Exceptions raised by Quollara."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from quollara.core.result import RunResult


class ErrorType(StrEnum):
    """What went wrong, in words a person or a program can act on."""

    INVALID_DATA = "invalid_data"
    """The data itself is malformed: fix the data."""

    INVALID_DEFINITION = "invalid_definition"
    """The suite or its source is defined in a way that cannot work here,
    such as ``member=`` for a file that is not a ZIP archive: fix the
    definition."""

    NOT_FOUND = "not_found"
    """A table, file or column is missing: check the name."""

    PERMISSION_DENIED = "permission_denied"
    """Not allowed to read or query: grant access."""

    LIMIT_EXCEEDED = "limit_exceeded"
    """A cap or quota was hit: raise it, or check fewer rows."""

    TIMED_OUT = "timed_out"
    """It took longer than the timeout: raise it, or check fewer rows."""

    UNAVAILABLE = "unavailable"
    """Not available right now: the connection was lost, the server is down,
    or the data changed while it was read. Run again."""

    NOT_SUPPORTED = "not_supported"
    """Quollara or the engine cannot do this."""

    UNKNOWN = "unknown"
    """Not recognized; the error's cause names the exact error."""


type Detail = str | int | float | bool | None
"""A fact about an error, such as an HTTP status, kept as plain JSON."""


class QuollaraError(Exception):
    """Base class for every error raised by Quollara.

    Its message is in Quollara's own words. Another error's message, which
    can quote the data, is never copied into it: raise ``from`` that error,
    and a run logs it.

    Attributes:
        error_type: What went wrong, if the code that raised the error knows;
            otherwise None, and a run tells from the error's cause.
        engine_code: The engine's or service's own code for the error, such
            as CKAN's ``"Not Found Error"``; None if it gave none.
        details: Facts about the error, such as ``{"http_status": 404}``.
        helps: What helps, as a sentence, when the raiser knows better than
            the general advice for its type; otherwise None. It is also the
            error's note, so it is shown under the message wherever the
            error itself is shown, as in a traceback.
        reason: Why the data could not be read or found, as a code from
            :mod:`quollara.core.reasons`, such as ``"csv_rows_uneven"``, when
            the raiser knows; otherwise None. A delivery records it.
    """

    error_type: ErrorType | None = None

    def __init__(
        self,
        *args: object,
        error_type: ErrorType | None = None,
        engine_code: str | None = None,
        details: Mapping[str, Detail] | None = None,
        helps: str | None = None,
        reason: str | None = None,
    ) -> None:
        """Initializes the error.

        Args:
            *args: The message, as for any exception.
            error_type: What went wrong, if the raiser knows.
            engine_code: The engine's or service's own code, if it gave one.
            details: Facts about the error; copied.
            helps: What helps, if the raiser knows better than the type.
            reason: Why the data could not be read or found, as a reason
                code, if the raiser knows.
        """
        super().__init__(*args)
        if error_type is not None:
            self.error_type = error_type
        self.engine_code = engine_code
        # A plain dict, so the error can still be pickled.
        self.details: dict[str, Detail] = dict(details or {})
        self.helps = helps
        self.reason = reason
        if helps is not None:
            self.add_note(helps)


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


class DatasetNotFoundError(SourceError):
    """The dataset itself is not there: no such file, folder or table.

    Sources raise it only when the dataset as a whole is missing, never for
    a missing column, so that a run checking a delivery can tell a delivery
    that is not there from one that cannot be read.
    """

    error_type = ErrorType.NOT_FOUND


class UnsupportedDatasetError(QuollaraError):
    """A runtime cannot read a dataset in any way the dataset offers.

    Raised by ``Runtime.bind`` before anything is read. A run reports it as
    an ``ERROR`` for every check, with the message.
    """

    error_type = ErrorType.NOT_SUPPORTED


class ExecutionError(QuollaraError):
    """A runtime could not compute.

    Raised by ``compute`` when the runtime fails as a whole. As the error of
    one key in ``ComputeResult.errors``, it is that key's alone.
    """


class IRTypeError(QuollaraError):
    """An IR expression does not type-check against a dataset's schema.

    The message describes the problem in terms of the expression as the user
    wrote it, for example ``~ expects a boolean, but col('quantity') is int64``.
    It is ``invalid_definition``, unless the raiser says otherwise, as for a
    missing column.
    """

    error_type = ErrorType.INVALID_DEFINITION


class ChecksFailedError(QuollaraError):
    """A run did not pass: a check or a run operation failed.

    Raised by ``RunResult.raise_for_failures()``, which lets a script or an
    orchestrator task fail when checks, execution, or a requested failing-row
    transfer fail.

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


# Python's own exception classes that say what went wrong, whoever raised
# them: a driver, the standard library, or a user-written source.
_BUILT_IN_TYPES: tuple[tuple[type[BaseException], ErrorType], ...] = (
    (FileNotFoundError, ErrorType.NOT_FOUND),
    (PermissionError, ErrorType.PERMISSION_DENIED),
    (TimeoutError, ErrorType.TIMED_OUT),
    (ConnectionError, ErrorType.UNAVAILABLE),
    (MemoryError, ErrorType.LIMIT_EXCEEDED),
)


def error_type_of(error: BaseException) -> ErrorType:
    """Returns what went wrong, from an error and the errors that caused it.

    Follows ``raise ... from ...`` inward. The outermost error that says
    wins: a Quollara error's own ``error_type``, or a built-in exception
    class with a known meaning, such as ``ConnectionError``. Anything else is
    unknown, never a guess.

    Args:
        error: The error a run caught.

    Returns:
        The error's type.
    """
    for link in causes(error):
        if isinstance(link, QuollaraError) and link.error_type is not None:
            return link.error_type
        for kind, error_type in _BUILT_IN_TYPES:
            if isinstance(link, kind):
                return error_type
    return ErrorType.UNKNOWN


def cause_of(error: BaseException) -> str | None:
    """Returns the class of the original error, unless Quollara found it.

    Args:
        error: The error a run caught.

    Returns:
        The class of the innermost error, following ``raise ... from ...``,
        that is not a Quollara error: a built-in by its name, such as
        ``"ConnectionError"``, and any other with its module, such as
        ``"google.api_core.exceptions.Forbidden"``. None if every error in
        the chain is Quollara's, so Quollara found the problem itself.
    """
    original = None
    for link in causes(error):
        if not isinstance(link, QuollaraError):
            original = link
    if original is None:
        return None
    kind = type(original)
    if kind.__module__ == "builtins":
        return kind.__qualname__
    return f"{kind.__module__}.{kind.__qualname__}"


def engine_code_of(error: BaseException) -> str | None:
    """Returns the engine's own code for an error.

    Args:
        error: The error a run caught.

    Returns:
        The code of the outermost Quollara error, following
        ``raise ... from ...``, that has one; None if none has.
    """
    for link in causes(error):
        if isinstance(link, QuollaraError) and link.engine_code is not None:
            return link.engine_code
    return None


def reason_of(error: BaseException) -> str | None:
    """Returns the reason code the Quollara errors in a chain give.

    Args:
        error: The error a run caught.

    Returns:
        The reason of the outermost Quollara error, following ``raise ...
        from ...``, that gives one; None if none does.
    """
    for link in causes(error):
        if isinstance(link, QuollaraError) and link.reason is not None:
            return link.reason
    return None


def details_of(error: BaseException) -> dict[str, Detail]:
    """Returns the facts the Quollara errors in a chain give about it.

    Args:
        error: The error a run caught.

    Returns:
        The details of every Quollara error, following ``raise ... from
        ...``, merged; where two give the same fact, the outer one's value.
    """
    merged: dict[str, Detail] = {}
    for link in reversed(list(causes(error))):
        if isinstance(link, QuollaraError):
            merged.update(link.details)
    return merged


def helps_of(error: BaseException) -> str | None:
    """Returns what helps, as the raiser of an error says.

    Args:
        error: The error a run caught.

    Returns:
        The ``helps`` of the outermost Quollara error, following
        ``raise ... from ...``, that has one; None if none has, and the
        general advice for the error's type applies.
    """
    for link in causes(error):
        if isinstance(link, QuollaraError) and link.helps is not None:
            return link.helps
    return None


def causes(error: BaseException) -> Iterator[BaseException]:
    """Yields an error, then each error it was raised from, outermost first.

    Only explicit causes (``raise ... from ...``) are followed; an error
    raised while handling another is not caused by it.

    Args:
        error: The outermost error.

    Yields:
        The errors, from ``error`` inward.
    """
    seen: set[int] = set()
    link: BaseException | None = error
    while link is not None and id(link) not in seen:
        seen.add(id(link))
        yield link
        link = link.__cause__
