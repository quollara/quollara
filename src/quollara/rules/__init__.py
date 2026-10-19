"""Built-in data-quality rules.

Rules declare what to compute in the ``quollara.core`` expression IR and decide
pass or fail from the computed values. They depend only on ``quollara.core``.
"""

from quollara.rules.matches import Matches
from quollara.rules.not_null import NotNull

__all__ = ["Matches", "NotNull"]
