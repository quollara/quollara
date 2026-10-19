"""Destinations for the rows that fail a run's checks.

Results and reports never contain data values. Pass a destination to
``qa.run(..., failing_rows=...)`` to capture failing rows from the run's own
read. Destinations depend only on ``quollara.core``.
"""

from quollara.export.memory import Memory

__all__ = ["Memory"]
