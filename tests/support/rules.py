"""Custom rules that exercise extension contracts beyond the built-in catalog."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from quollara.core import ir
from quollara.core.rule import Outcome, Rule


@dataclass(frozen=True)
class MeanAtLeast(Rule):
    """Check a column's mean without assigning failures to individual rows."""

    column: str
    minimum: float = 0.0
    rule_type: ClassVar[str] = "mean_at_least"
    revision: ClassVar[int] = 1

    def metrics(self) -> Mapping[str, ir.Agg]:
        return {"mean": ir.mean(ir.col(self.column))}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        mean = values["mean"]
        return Outcome.within(mean, minimum=self.minimum, message=f"mean is {mean}")

    def describe(self) -> str:
        return f"mean of {self.column} is at least {self.minimum:g}"
