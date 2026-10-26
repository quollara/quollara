"""Native Trino tables and views, held remotely for one run."""

from quollara.sources.trino._source import Trino, TrinoTable

__all__ = ["Trino", "TrinoTable"]
