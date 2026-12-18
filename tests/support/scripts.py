"""Loading the scripts in .github/scripts, which are not part of the package."""

from __future__ import annotations

import functools
import importlib.util
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]


@functools.cache
def script(name: str) -> ModuleType:
    """Returns a script in .github/scripts, loaded from its path.

    Args:
        name: The script's name without ``.py``, such as ``pypi_readme``.

    Returns:
        The script as a module, loaded once.
    """
    path = ROOT / ".github" / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
