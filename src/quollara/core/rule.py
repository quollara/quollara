"""The rule contract: declarative data-quality checks.

A rule never touches data. It declares the metrics it needs in the expression
IR, and decides pass or fail from the values a runtime computed. Thresholds and
decision logic therefore live in one place and work on every runtime.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar, Self

from quollara.core import ir
from quollara.core.result import Scalar, Severity


@dataclass(frozen=True, slots=True)
class Outcome:
    """A rule's decision about the data.

    Attributes:
        passed: Whether the data satisfied the rule.
        observed: The value the rule observed, for example a match ratio.
        expected: The value or threshold the rule expected.
        failing_count: The number of failing values or rows, if applicable.
        message: Additional detail about the decision.
    """

    passed: bool
    observed: Scalar = None
    expected: Scalar = None
    failing_count: int | None = None
    message: str | None = None

    @classmethod
    def passed_if(
        cls,
        condition: bool,
        *,
        observed: Scalar = None,
        expected: Scalar = None,
        failing_count: int | None = None,
        message: str | None = None,
    ) -> Outcome:
        """Returns an outcome that passed if ``condition`` is true.

        Args:
            condition: Whether the data satisfied the rule.
            observed: The value the rule observed.
            expected: The value or threshold the rule expected.
            failing_count: The number of failing values or rows.
            message: Additional detail about the decision.
        """
        return cls(
            passed=condition,
            observed=observed,
            expected=expected,
            failing_count=failing_count,
            message=message,
        )

    @classmethod
    def vacuous_pass(cls, message: str = "no values to check") -> Outcome:
        """Returns a passing outcome for a rule that had nothing to check.

        For example, a validity rule passes vacuously when its column has no
        non-null values.

        Args:
            message: Why there was nothing to check.
        """
        return cls(passed=True, message=message)


@dataclass(frozen=True, kw_only=True)
class Rule(ABC):
    """Base class of every data-quality rule.

    Subclasses must be frozen dataclasses: rules are pure data. Each concrete
    rule declares its ``rule_type``. Its own fields may be positional, because
    the base fields are keyword-only::

        @dataclass(frozen=True)
        class NotNull(Rule):
            rule_type: ClassVar[str] = "not_null"
            column: str

        NotNull("Licence No.", severity=Severity.WARN)

    ``metrics()`` must be pure and cheap. It is also called when a suite is
    defined, to derive ``referenced_columns`` and ``check_id``.

    Attributes:
        rule_type: Stable identifier of the type of rule, such as
            ``"not_null"``, used in check IDs and results. It is declared
            explicitly, so renaming a rule class never changes check IDs.
            Intermediate base classes may leave it to their subclasses.
        name: An explicit check ID. Required when two checks in a suite would
            otherwise get the same derived ID.
        severity: How a violation affects the outcome of a run.
    """

    rule_type: ClassVar[str]
    name: str | None = None
    severity: Severity = Severity.ERROR

    def __new__(cls, *args: Any, **kwargs: Any) -> Self:
        """Refuses to create a rule whose class does not declare ``rule_type``.

        Raises:
            TypeError: If the class is abstract, or no class in its hierarchy
                declares ``rule_type``.
        """
        instance = super().__new__(cls)  # raises first for abstract classes
        if not isinstance(getattr(cls, "rule_type", None), str):
            raise TypeError(
                f"{cls.__name__} must declare its rule type, for example "
                'rule_type: ClassVar[str] = "my_rule"'
            )
        return instance

    @abstractmethod
    def metrics(self) -> Mapping[str, ir.Agg]:
        """Returns the aggregations this rule needs, by metric name."""

    @abstractmethod
    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Decides whether the data satisfied the rule.

        Args:
            values: The computed value of every metric from ``metrics()``, by
                metric name, as plain Python scalars.

        Returns:
            The rule's decision.
        """

    @abstractmethod
    def describe(self) -> str:
        """Returns a human-readable statement of the rule, used in reports."""

    def failing_rows(self) -> ir.Expr | None:
        """Returns the condition that is true for this rule's failing rows.

        The rows it selects are what failing-row export captures. Where the
        rule reports a ``failing_count``, the condition must select exactly
        that many rows.

        Returns:
            A boolean row expression, or None if the rule has no row-level
            condition, as for a row count.
        """
        return None

    @property
    def referenced_columns(self) -> tuple[str, ...]:
        """The columns this rule's metrics reference, in order of appearance."""
        return ir.referenced_columns(*self.metrics().values())

    @property
    def check_id(self) -> str:
        """The check's identifier within a suite.

        This is ``name`` if set. Otherwise it is derived from the rule type and
        referenced columns, for example ``"not_null:Licence No."``, or just the
        rule type for a rule that references no columns.
        """
        if self.name:
            return self.name
        columns = self.referenced_columns
        return f"{self.rule_type}:{','.join(columns)}" if columns else self.rule_type
