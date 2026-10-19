"""Built-in data-quality rules.

Rules declare what to compute in the ``quollara.core`` expression IR and decide
pass or fail from the computed values. They depend only on ``quollara.core``.
"""

from quollara.rules.between import Between
from quollara.rules.in_set import InSet
from quollara.rules.matches import Matches
from quollara.rules.not_null import NotNull

__all__ = ["Between", "InSet", "Matches", "NotNull"]
