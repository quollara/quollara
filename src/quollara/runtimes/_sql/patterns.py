"""Portable regular expressions for the SQL dialects.

The translation is shared by every runtime (:mod:`quollara.runtimes._patterns`);
here a pattern a flavour cannot write becomes the dialect's refusal, the
error of the checks that use it alone.
"""

from __future__ import annotations

from quollara.runtimes._patterns import (
    JAVA,
    POSIX,
    POSTGRESQL,
    RE2_FLAVOUR,
    Flavour,
    Translated,
    UnsupportedPatternError,
)
from quollara.runtimes._sql.compiler import UnsupportedSqlError

__all__ = ["JAVA", "POSIX", "POSTGRESQL", "RE2_FLAVOUR", "translated"]


def translated(flavour: Flavour, pattern: str) -> Translated:
    """Writes a pattern the IR accepts in a dialect's flavour.

    Raises:
        UnsupportedSqlError: If the flavour cannot write it exactly.
    """
    try:
        return flavour.translate(pattern)
    except UnsupportedPatternError as exc:
        raise UnsupportedSqlError(str(exc)) from exc
