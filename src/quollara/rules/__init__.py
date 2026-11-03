"""Built-in data-quality rules.

Each rule says what to compute, as expressions, and decides pass or fail
from the computed values, so it runs the same on every runtime.
"""

# Rules depend only on quollara.core; the import contracts enforce it.

from quollara.rules.absent import Absent
from quollara.rules.all_or_none import AllOrNone
from quollara.rules.between import Between
from quollara.rules.columns_ascending import ColumnsAscending
from quollara.rules.columns_equal import ColumnsEqual
from quollara.rules.date_format import DateFormat
from quollara.rules.in_set import InSet
from quollara.rules.length_between import LengthBetween
from quollara.rules.matches import Matches
from quollara.rules.not_in_set import NotInSet
from quollara.rules.not_matches import NotMatches
from quollara.rules.not_null import NotNull
from quollara.rules.satisfies import Satisfies
from quollara.rules.sum_equals import SumEquals
from quollara.rules.unique import Unique

__all__ = [
    "Absent",
    "AllOrNone",
    "Between",
    "ColumnsAscending",
    "ColumnsEqual",
    "DateFormat",
    "InSet",
    "LengthBetween",
    "Matches",
    "NotInSet",
    "NotMatches",
    "NotNull",
    "Satisfies",
    "SumEquals",
    "Unique",
]
