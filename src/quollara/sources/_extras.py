"""The check that a source's optional driver is installed."""

from __future__ import annotations

from importlib.util import find_spec

from quollara.core.errors import MissingDependencyError


def require(module: str, extra: str, needed_by: str) -> None:
    """Checks that a driver is installed, without importing it.

    Args:
        module: The driver's import name, such as ``google.cloud.bigquery``.
        extra: The Quollara extra that installs it, such as ``bigquery``.
        needed_by: What needs it, such as ``BigQuery tables``.

    Raises:
        MissingDependencyError: If the module cannot be found, with the
            install command in the message.
    """
    try:
        # Finding a submodule imports its parent packages, but never the
        # module itself.
        found = find_spec(module) is not None
    except ModuleNotFoundError:
        found = False
    if not found:
        raise MissingDependencyError(
            f"{needed_by} need the {extra} extra: pip install 'quollara[{extra}]'"
        )
