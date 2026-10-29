"""Per-key errors, as a run would say them."""

from collections.abc import Mapping

from quollara.core.errors import ErrorType, QuollaraError, error_type_of


def messages(errors: Mapping[str, QuollaraError]) -> dict[str, str]:
    """Returns each key's error message."""
    return {key: str(error) for key, error in errors.items()}


def typed(errors: Mapping[str, QuollaraError]) -> dict[str, tuple[ErrorType, str]]:
    """Returns each key's error as its type, as a run reads it, and its message."""
    return {key: (error_type_of(error), str(error)) for key, error in errors.items()}
