"""Where data comes from: each source is read as one snapshot per run."""

# Sources depend on core and the format readers, never on rules, runtimes,
# or reports, and connectors never import each other; the import contracts
# enforce it.

from quollara.sources.ckan import Ckan, CkanResource
from quollara.sources.file import File
from quollara.sources.memory import InMemory

__all__ = ["Ckan", "CkanResource", "File", "InMemory"]
