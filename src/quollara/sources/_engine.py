"""What an engine's own error codes mean, for the SQL engine connectors."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from quollara.core.errors import Detail, ErrorType, ExecutionError, QuollaraError


@dataclass(frozen=True, slots=True)
class Meaning:
    """What one of an engine's codes, or one of its driver's classes, means.

    Attributes:
        type: What went wrong; None if the code says nothing a person can
            act on, and the error's class decides.
        says: What happened, after the engine's name, such as "could not
            find the table"; None to say "reported <code>".
        helps: What helps, when it is more specific than the type's general
            advice; otherwise None.
    """

    type: ErrorType | None = None
    says: str | None = None
    helps: str | None = None


UNMAPPED = Meaning()
"""A code, or a class, that a connector does not map: its class decides."""


def engine_error(
    engine: str,
    code: str | None,
    meaning: Meaning,
    cause: BaseException,
    *,
    error: type[QuollaraError] = ExecutionError,
    details: Mapping[str, Detail] | None = None,
) -> QuollaraError:
    """Returns the error for an engine's failure, in Quollara's words.

    The message names the engine's code, or the error's class when there is
    none, and never the engine's own text, which can quote the data. The run
    logs that text.

    Args:
        engine: The engine's name, such as ``"Trino"``.
        code: The engine's own code for the failure, if it gave one.
        meaning: What the code, or the error's class, means.
        cause: The engine's or driver's error.
        error: The class to raise: ``SourceError`` while reading, or
            ``ExecutionError`` once the read is held.
        details: Facts about the failure, such as a job ID.

    Returns:
        The error, to raise ``from`` the cause.
    """
    shown = code if code is not None else type(cause).__name__
    if meaning.says is not None:
        reason = f"{engine} {meaning.says} ({shown})"
    elif code is not None:
        reason = f"{engine} reported {code}"
    else:
        reason = f"{engine} failed ({shown})"
    return error(
        reason,
        error_type=meaning.type,
        engine_code=code,
        details=details,
        helps=meaning.helps,
    )
