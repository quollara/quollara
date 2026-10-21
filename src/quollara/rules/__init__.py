"""Built-in data-quality rules.

Each rule says what to compute, as expressions, and decides pass or fail
from the computed values, so it runs the same on every runtime.
"""

# Rules depend only on quollara.core; the import contracts enforce it.

from quollara.rules.between import Between
from quollara.rules.in_set import InSet
from quollara.rules.matches import Matches
from quollara.rules.not_null import NotNull
from quollara.rules.satisfies import Satisfies
from quollara.rules.unique import Unique

__all__ = ["Between", "InSet", "Matches", "NotNull", "Satisfies", "Unique"]
