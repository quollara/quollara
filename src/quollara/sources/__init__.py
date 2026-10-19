"""Connectors that read data from external systems as Arrow record batches.

Sources depend only on ``quollara.core``; they never import rules, runtimes,
or reporting.
"""

from quollara.sources.memory import InMemory

__all__ = ["InMemory"]
