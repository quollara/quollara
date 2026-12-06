"""The rule contract: declarative data-quality checks.

A rule never touches data. It declares the metrics it needs as Quollara
expressions, and decides pass or fail from the values a runtime computed. Thresholds and
decision logic therefore live in one place and work on every runtime.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import MAX_EMAX, MIN_EMIN, Decimal, localcontext
from functools import wraps
from inspect import getattr_static
from types import MethodType
from typing import Any, ClassVar, Self, assert_never

from quollara.core import ir
from quollara.core.result import Requirement, Scalar, Severity, Unit
from quollara.core.words import in_words

__all__ = ["Outcome", "Requirement", "Rule", "Unit"]


@dataclass(frozen=True, slots=True)
class Outcome:
    """A rule's decision about the data.

    Prefer ``within`` for a rule that passes when a value is in a range,
    so that reports can show the range.

    Attributes:
        passed: Whether the data satisfied the rule.
        observed: The value the rule observed, for example a match ratio.
        unit: What kind of quantity ``observed`` and the range's ends are,
            if any.
        required: The range ``observed`` had to be in, if the rule decided
            by one. ``passed`` must agree with it.
        failing: How many rows failed, for a rule that judges rows one by
            one; None otherwise, as for a custom check of an aggregate.
        skipped: How many rows the rule skipped because a value it needs is
            missing: they neither pass nor fail. Given exactly when
            ``failing`` is, so that a run can count the rows that passed.
        missing_columns: The columns that were missing in the skipped rows,
            in order; given exactly when ``skipped`` is positive.
        message: Additional detail about the decision.
    """

    passed: bool
    observed: Scalar = None
    unit: Unit | None = None
    required: Requirement | None = None
    failing: int | None = None
    skipped: int | None = None
    missing_columns: tuple[str, ...] = ()
    message: str | None = None

    def __post_init__(self) -> None:
        """Validates that the outcome says what it means.

        Raises:
            ValueError: If ``passed`` contradicts ``required``, a value does
                not fit ``unit`` (a share must be a number from 0 to 1, and
                a count a non-negative integer), ``failing`` or ``skipped``
                is not a non-negative integer, one is given without the
                other, or ``missing_columns`` is given without skipped rows,
                or missing with them.
            TypeError: If ``observed`` cannot be compared with the range, or
                ``missing_columns`` holds anything but strings.
        """
        _check_counts(self.failing, self.skipped, self.missing_columns)
        object.__setattr__(self, "missing_columns", tuple(self.missing_columns))
        required = self.required
        if self.unit is not None:
            ends = (required.minimum, required.maximum) if required else ()
            for value in (self.observed, *ends):
                if value is not None and not _fits(value, self.unit):
                    raise ValueError(f"{value!r} is not a {self.unit.value}")
        if required is not None and self.passed != required.admits(self.observed):
            place = "outside" if self.passed else "inside"
            raise ValueError(
                f"passed is {self.passed}, but the observed value "
                f"{self.observed!r} is {place} the required range"
            )

    @classmethod
    def passed_if(
        cls,
        condition: bool,
        *,
        observed: Scalar = None,
        unit: Unit | None = None,
        failing: int | None = None,
        skipped: int | None = None,
        missing_columns: Sequence[str] = (),
        message: str | None = None,
    ) -> Outcome:
        """Returns an outcome that passed if ``condition`` is true.

        For a decision that is a range, use ``within``.

        Args:
            condition: Whether the data satisfied the rule.
            observed: The value the rule observed.
            unit: What kind of quantity ``observed`` is.
            failing: How many rows failed; given with ``skipped``.
            skipped: How many rows the rule skipped because a value it needs
                is missing.
            missing_columns: The columns missing in the skipped rows.
            message: Additional detail about the decision.

        Raises:
            ValueError: If ``observed`` does not fit ``unit``, or the skipped
                rows and their columns don't agree.
        """
        return cls(
            passed=condition,
            observed=observed,
            unit=unit,
            failing=failing,
            skipped=skipped,
            missing_columns=tuple(missing_columns),
            message=message,
        )

    @classmethod
    def within(
        cls,
        observed: Scalar,
        *,
        minimum: Scalar = None,
        maximum: Scalar = None,
        unit: Unit | None = None,
        failing: int | None = None,
        skipped: int | None = None,
        missing_columns: Sequence[str] = (),
        message: str | None = None,
    ) -> Outcome:
        """Returns an outcome that passed if ``observed`` is in a range.

        Both ends are inclusive. Reports show the range beside the observed
        value, so they never show a status the range contradicts.

        Example:
            ```python
            Outcome.within(share, minimum=self.mostly, unit=Unit.SHARE)
            Outcome.within(rows, minimum=1, maximum=1000, unit=Unit.COUNT)
            ```

        Args:
            observed: The value the rule observed. None never passes.
            minimum: The least passing value, or None for no lower end.
            maximum: The greatest passing value, or None for no upper end.
            unit: What kind of quantity ``observed`` and the ends are.
            failing: How many rows failed; given with ``skipped``.
            skipped: How many rows the rule skipped because a value it needs
                is missing.
            missing_columns: The columns missing in the skipped rows.
            message: Additional detail about the decision.

        Raises:
            ValueError: If both ends are None, an end is NaN, the minimum is
                greater than the maximum, a value does not fit ``unit``, or
                the skipped rows and their columns don't agree.
            TypeError: If ``observed`` cannot be compared with an end.
        """
        required = Requirement(minimum, maximum)
        return cls(
            passed=required.admits(observed),
            observed=observed,
            unit=unit,
            required=required,
            failing=failing,
            skipped=skipped,
            missing_columns=tuple(missing_columns),
            message=message,
        )

    @classmethod
    def near(
        cls,
        observed: Scalar,
        target: int | float | Decimal,
        *,
        within: int | float | Decimal,
        unit: Unit | None = None,
        failing: int | None = None,
        skipped: int | None = None,
        missing_columns: Sequence[str] = (),
        message: str | None = None,
    ) -> Outcome:
        """Returns an outcome that passed within a tolerance of ``target``.

        Both ends are inclusive. They are computed from the numbers' decimal
        text, so ``61800666026.49`` with ``within=0.005`` requires
        ``61800666026.485`` to ``61800666026.495``. Float and Decimal targets
        keep their type; an integer target uses the tolerance's numeric type.
        A float end beyond Float64's range becomes an infinity, as in
        ``within`` with an infinite end.

        Example:
            ```python
            Outcome.near(average_order_total, 42.50, within=0.005)
            ```

        Args:
            observed: The value the rule observed. None never passes.
            target: The finite number the observed value should be near.
            within: A finite, non-negative absolute tolerance.
            unit: What kind of quantity ``observed`` and the ends are.
            failing: How many rows failed; given with ``skipped``.
            skipped: How many rows the rule skipped because a value it needs
                is missing.
            missing_columns: The columns missing in the skipped rows.
            message: Additional detail about the decision.

        Returns:
            An outcome requiring ``target - within`` through ``target + within``.

        Raises:
            TypeError: If ``target`` or ``within`` is not an int, float or
                Decimal (bool is excluded), or the observation cannot be
                compared with the ends.
            ValueError: If ``target`` or ``within`` is not finite, ``within``
                is negative, a value does not fit ``unit``, or the skipped
                rows and their columns don't agree.
        """
        low, high = _near_ends(target, within)
        return cls.within(
            observed,
            minimum=low,
            maximum=high,
            unit=unit,
            failing=failing,
            skipped=skipped,
            missing_columns=missing_columns,
            message=message,
        )

    @classmethod
    def vacuous_pass(
        cls,
        message: str = "no values to check",
        *,
        skipped: int | None = None,
        missing_columns: Sequence[str] = (),
    ) -> Outcome:
        """Returns a passing outcome for a rule that had nothing to check.

        For example, a validity rule passes vacuously when every value of its
        column is missing, and skips every row.

        Args:
            message: Why there was nothing to check.
            skipped: How many rows the rule skipped because a value it needs
                is missing.
            missing_columns: The columns missing in the skipped rows.
        """
        return cls(
            passed=True,
            failing=None if skipped is None else 0,
            skipped=skipped,
            missing_columns=tuple(missing_columns),
            message=message,
        )


def _near_ends(
    target: int | float | Decimal, within: int | float | Decimal
) -> tuple[int | float | Decimal, int | float | Decimal]:
    """Builds exact decimal-text bounds without using the ambient context."""
    decimals = []
    for name, value in (("target", target), ("within", within)):
        if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
            raise TypeError(f"{name} must be an int, float or Decimal, not {value!r}")
        number = Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
        if not number.is_finite():
            raise ValueError(f"{name} must be finite, got {value!r}")
        decimals.append(number)
    center, tolerance = decimals
    if tolerance < 0:
        raise ValueError(f"within must be non-negative, got {within!r}")
    if isinstance(target, int) and isinstance(within, int):
        return target - within, target + within
    # Align the decimal places and leave one digit for a carry. Even a
    # caller's low Decimal precision must not round the required range.
    exponent = min(int(number.as_tuple().exponent) for number in decimals)
    precision = max(number.adjusted() for number in decimals) - exponent + 2
    with localcontext() as context:
        context.prec = max(1, precision)
        context.Emax = MAX_EMAX
        context.Emin = MIN_EMIN
        low, high = center - tolerance, center + tolerance
    if isinstance(target, Decimal) or (
        isinstance(target, int) and isinstance(within, Decimal)
    ):
        return low, high
    return float(low), float(high)


class _ScopedDescription:
    """Adds scope to an author's description while preserving method binding."""

    def __init__(self, method: Any) -> None:
        self.method = method

        @wraps(method)
        def scoped(rule: Rule) -> str:
            body: str = method.__get__(rule, type(rule))()
            # An override may build on super().describe(). Only the outer
            # method adds the scope, after the whole description is written.
            if rule.where is None or getattr_static(type(rule), "describe") is not self:
                return body
            return f"For rows where {in_words(rule.where)}, {body}"

        self.scoped = scoped

    def __get__(self, rule: Rule | None, owner: type[Rule]) -> Callable[..., str]:
        if rule is None:
            # Static and class methods also work without a rule instance.
            if isinstance(self.method, staticmethod | classmethod):
                return self.method.__get__(None, owner)
            return self.scoped
        return MethodType(self.scoped, rule)


@dataclass(frozen=True, kw_only=True)
class Rule(ABC):
    """Base class of every data-quality rule.

    Subclasses must be frozen dataclasses: rules are pure data. Each rule
    class that is used in a suite declares its ``rule_type`` and its own
    ``revision``. Its own fields may be positional, because the base fields
    are keyword-only:

    ```python
    @dataclass(frozen=True)
    class NotNull(Rule):
        rule_type: ClassVar[str] = "not_null"
        revision: ClassVar[int] = 1
        column: str

    NotNull("order_id", severity=Severity.WARN)
    ```

    ``metrics()`` must be pure and cheap. It is also called when a suite is
    defined, to derive ``referenced_columns`` and ``check_id``, and to record
    the check's definition, whose hash is its version. A field must hold
    plain values (bool, int, float, Decimal, str, dates and times, enums,
    Arrow types, and lists, tuples, sets and dicts of them) or expressions. A
    decision must not depend on the check's name or description, or on
    anything outside its fields.

    Attributes:
        rule_type: Stable identifier of the type of rule, such as
            ``"not_null"``, used in check IDs and results. It is declared
            explicitly, so renaming a rule class never changes check IDs.
            Intermediate base classes may leave it to their subclasses.
        revision: A whole number from 1, declared by the rule class itself,
            not inherited. Raise it when what the rule decides changes in a
            way its fields and expressions do not show: its ``evaluate()``,
            or a field's default. A change of field values or expressions
            changes the version by itself; rewording and refactoring that
            keep the meaning need no new revision.
        name: An explicit check ID. Required when two checks in a suite would
            otherwise get the same derived ID.
        severity: How a violation affects the outcome of a run.
        description: The check in the suite author's words, such as
            ``"sku is a catalog code"``. Reports show it as written instead
            of ``describe()``, which results keep as the check's statement.
        where: A condition that limits the check to some rows, such as
            ``ir.col("status").eq("paid")``. The check runs as if the dataset
            held only the rows where the condition is true; a row it cannot
            decide, because a value it needs is missing, is left out, as with
            any filter. The check's ID does not change.
    """

    rule_type: ClassVar[str]
    revision: ClassVar[int]
    name: str | None = None
    severity: Severity = Severity.ERROR
    description: str | None = None
    where: ir.Expr | None = None

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Includes the rule's scope when its public description is read."""
        super().__init_subclass__(**kwargs)
        describe = getattr_static(cls, "describe")
        if not isinstance(describe, _ScopedDescription) and not getattr(
            describe, "__isabstractmethod__", False
        ):
            cls.describe = _ScopedDescription(describe)  # type: ignore[method-assign,assignment]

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
        """Describes the check, including its scope, as shown in run records.

        Implementations supply the check in words, including how it handles
        missing values. The base class adds the rule's ``where=`` automatically.
        """

    def failing_rows(self) -> ir.Expr | None:
        """Returns the condition that is true for this rule's failing rows.

        The rows it selects are what failing-row capture selects. Where the
        rule reports ``failing``, the condition must select exactly that
        many rows.

        Returns:
            A boolean row expression, or None if the rule has no row-level
            condition, as for a custom aggregate-only check.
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
        referenced columns, for example ``"not_null:order_id"``, or just the
        rule type for a rule that references no columns.
        """
        if self.name:
            return self.name
        columns = self.referenced_columns
        return f"{self.rule_type}:{','.join(columns)}" if columns else self.rule_type


def columns_read(rule: Rule) -> tuple[str, ...]:
    """Returns every column a check reads, so what is missing in it counts.

    Args:
        rule: The rule.

    Returns:
        The columns its metrics reference, in order of appearance, then any
        that only its failing-row condition or its ``where=`` reads.
    """
    rows = rule.failing_rows()
    return ir.referenced_columns(
        *rule.metrics().values(),
        *(() if rows is None else (rows,)),
        *(() if rule.where is None else (rule.where,)),
    )


def validate_ir(rule: Rule, metrics: object, condition: object) -> None:
    """Checks that a rule's metrics, condition, and ``where=`` are IR.

    This catches, when a suite is defined, mistakes such as the bool that
    Python's ``==`` gives.

    Args:
        rule: The rule, for its ``where=`` condition.
        metrics: What the rule's ``metrics()`` returned.
        condition: What the rule's ``failing_rows()`` returned.

    Raises:
        TypeError: If ``metrics`` is not a mapping, or a metric, the
            condition, or ``where=`` is not IR of the right kind. The message
            starts with the place, such as ``failing_rows(): ``.
    """
    if not isinstance(metrics, Mapping):
        raise TypeError(
            f"metrics() returned a {type(metrics).__name__}, not a mapping of "
            "names to IR aggregations"
        )
    parts: list[tuple[str, object, type[ir.Node]]] = [
        (f"metrics()[{name!r}]", metric, ir.Agg) for name, metric in metrics.items()
    ]
    if condition is not None:
        parts.append(("failing_rows()", condition, ir.Expr))
    if rule.where is not None:
        parts.append(("where=", rule.where, ir.Expr))
    for place, node, kind in parts:
        try:
            ir.validate(node, kind)
        except TypeError as exc:
            raise TypeError(f"{place}: {exc}") from exc


def _check_counts(
    failing: int | None, skipped: int | None, missing_columns: Sequence[str]
) -> None:
    for name, count in (("failing", failing), ("skipped", skipped)):
        if count is not None and (
            isinstance(count, bool) or not isinstance(count, int) or count < 0
        ):
            raise ValueError(f"{name} must be a non-negative integer, got {count!r}")
    # A rule that judges rows one by one says both how many failed and how
    # many it skipped, so that a run can count the rows that passed.
    if (failing is None) != (skipped is None):
        raise ValueError(
            "failing and skipped are given together, by a rule that judges "
            "rows one by one, or not at all"
        )
    if isinstance(missing_columns, str) or not all(
        isinstance(column, str) for column in missing_columns
    ):
        raise TypeError(
            f"missing_columns must be a sequence of column names, got "
            f"{missing_columns!r}"
        )
    if skipped and not missing_columns:
        raise ValueError(
            f"{skipped} rows were skipped, so missing_columns must name the "
            "columns that were missing"
        )
    if missing_columns and not skipped:
        raise ValueError(
            "missing_columns names the columns of skipped rows, but no rows "
            "were skipped"
        )


def _fits(value: Scalar, unit: Unit) -> bool:
    if isinstance(value, bool):
        return False
    match unit:
        case Unit.SHARE:
            return isinstance(value, int | float | Decimal) and 0 <= value <= 1
        case Unit.COUNT:
            return isinstance(value, int) and value >= 0
        case _:
            assert_never(unit)
