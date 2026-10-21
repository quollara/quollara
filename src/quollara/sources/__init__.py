"""Sources: where data comes from, read as one snapshot per run.

Sources use shared format readers and the core dataset contract; they never
import rules, runtimes, or reports. Format readers never import sources.
"""

from quollara.sources.ckan import Ckan, CkanResource
from quollara.sources.file import File
from quollara.sources.memory import InMemory

__all__ = ["Ckan", "CkanResource", "File", "InMemory"]
