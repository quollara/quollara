"""Sources: where data comes from, read as one snapshot per run.

Sources depend only on ``quollara.core``; they never import rules, runtimes,
or reports.
"""

from quollara.sources.ckan import Ckan, CkanResource
from quollara.sources.file import File
from quollara.sources.memory import InMemory

__all__ = ["Ckan", "CkanResource", "File", "InMemory"]
