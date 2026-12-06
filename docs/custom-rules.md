# Custom rules

A custom `Rule` declares measures and uses their values to decide an `Outcome`.
The runtime computes those measures with the other checks. Define a reusable
rule when several teams need the same decision and explanation.

## Rule declaration

Implement the measures, row condition, decision and statement in a frozen
dataclass. The runtime calls `metrics` and `failing_rows` to plan the run, then
`evaluate` with the measured values. `describe` gives the check's sentence in
reports.

```python
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime
from quollara.core import ir
from quollara.core.rule import Outcome, Rule, Unit


@dataclass(frozen=True)
class Positive(Rule):
    """Every value of a column is greater than zero; missing values are skipped."""

    rule_type: ClassVar[str] = "positive"
    revision: ClassVar[int] = 1
    column: str

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Returns the measures the decision needs, by name."""
        column = ir.col(self.column)
        return {
            "not_positive": ir.count_where(column.le(0)),
            "missing": ir.count_where(column.is_null()),
            "invalid": ir.count_invalid(),
        }

    def failing_rows(self) -> ir.Expr:
        """Returns the condition that selects a failing row."""
        return ir.col(self.column).le(0)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Decides the outcome from the measured values.

        Args:
            values: Each measure from `metrics`, by name.

        Returns:
            A failure if any value is not positive or any row is invalid.
        """
        bad, missing = values["not_positive"], values["missing"]
        return Outcome.within(
            bad + values["invalid"],
            maximum=0,
            unit=Unit.COUNT,
            failing=bad,
            skipped=missing,
            missing_columns=[self.column] if missing else [],
            message=f"{bad} nonpositive values and {values['invalid']} invalid rows",
        )

    def describe(self) -> str:
        """Returns the check's sentence, as reports show it."""
        return (
            f"{self.column} is greater than zero. "
            f"Rows missing {self.column} are skipped."
        )
```

## A run with the rule

Use the rule in a suite like a built-in rule.

```python
orders = qa.sources.InMemory({"quantity": [5, 0, None]}, name="orders")
check = qa.run(
    qa.Suite("orders", dataset=orders, checks=[Positive("quantity")]),
    runtime=PolarsRuntime(),
).checks[0]
print(check.check_id)
print(f"  Status:   {check.status.value}")
print(f"  Failing:  {check.failing}")
print(f"  Skipped:  {check.skipped}")
```

```text
positive:quantity
  Status:   failed
  Failing:  1
  Skipped:  1
```

## Reference evaluation

Try the rule on a boundary value before using it in a job.

```python
tried = qa.testing.evaluate(
    Positive("quantity"),
    [{"quantity": 1}, {"quantity": 0}, {"quantity": None}],
)
# Rows are numbered by their position in the list, from 0.
print(f"Failing rows:  {list(tried.failing)}")
print(f"Skipped rows:  {list(tried.skipped)}")
print(f"Passed:        {tried.passed}")
```

```text
Failing rows:  [1]
Skipped rows:  [2]
Passed:        False
```

Supply failing and skipped counts together for a row check. Keep those counts
consistent with the failing-row condition. The run counts invalid rows
separately. Request `ir.count_invalid()` to include them in the decision. Here
the observed measure counts nonpositive and invalid values, while the
failing-row count includes only nonpositive values.

## Aggregate decisions

Omit both row counts for an aggregate-only decision. The reference evaluation
then reports the outcome without a row verdict. `Outcome.within` expresses an
inclusive range in the specified unit. `Outcome.near` uses an absolute
tolerance on a numeric target. `Outcome.passed_if` takes the rule author's
Boolean decision. A computation error prevents the rule from receiving its
measures. An error in `evaluate` occurs during the decision.

## Aggregate-only evaluation

Require at least one positive quantity in the selected batch. The rule has no
failing-row condition, so it decides from one measure alone.

```python
@dataclass(frozen=True)
class HasPositive(Rule):
    """At least one value of a column is greater than zero."""

    rule_type: ClassVar[str] = "has_positive"
    revision: ClassVar[int] = 1
    column: str

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Returns the one measure: how many values are positive."""
        return {"positive": ir.count_where(ir.col(self.column).gt(0))}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if at least one value is positive."""
        count = values["positive"]
        return Outcome.within(
            count,
            minimum=1,
            unit=Unit.COUNT,
            message=f"{count} positive quantities",
        )

    def describe(self) -> str:
        """Returns the check's sentence, as reports show it."""
        return f"At least one {self.column} is positive."
```

Try it on rows where no quantity is positive. An aggregate-only decision gives
no verdict per row.

```python
tried = qa.testing.evaluate(
    HasPositive("quantity"),
    [{"quantity": 0}, {"quantity": None}],
)
print(f"Passed:    {tried.passed}")
print(f"Verdicts:  {list(tried.verdicts) or 'none, as no row is judged'}")
```

```text
Passed:    False
Verdicts:  none, as no row is judged
```

## Definition versions

Declare a positive integer revision on each rule class. Increase it when a
change to the decision is invisible in the declared fields and expressions.
Store recordable values such as Python scalars, decimals, dates, Arrow types,
expressions or containers of these values. Changing a mutable field after suite
construction invalidates the declaration. Create a new suite for the changed
rule. See [Check options](checks.md), [Testing checks](testing.md) and
[Results](results.md) for the caller's view.
