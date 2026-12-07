# Custom rules

A custom rule is a rule you write yourself, as a Python class. Use it in a
suite like a built-in rule: every runtime computes it, the record keeps its
definition and version, and `qa.testing.evaluate` tries it on rows you write.

Write one when no built-in rule fits and a [condition](conditions/write.md)
is not enough: for a requirement about the whole data, such as an average,
or for a requirement that your teams share, with its own name and wording.
A requirement about the values of one row is usually a condition with
`qa.rules.Satisfies`, with no class to write.

## How a rule works

A rule never reads rows. It asks for values, such as "how many quantities
are not positive", and decides from them. The runtime computes the values
where the data is, in Python or inside a warehouse, together with every other
check of the suite. So one rule runs on every runtime, and its decision is
plain Python that you can test.

A rule has four parts:

| Part | What it does | When it is used |
| --- | --- | --- |
| `metrics()` | Names the values the rule needs, written with [`ir`](conditions/README.md), such as `ir.count_where(...)` or `ir.mean(...)`. | When the suite is declared, for the check's ID and version, and when the run plans its work. |
| `evaluate(values)` | Decides an `Outcome` from the computed values. | After the runtime has computed every value. |
| `describe()` | Says the check in words, including how missing values are treated. | In the result, the report and the record. |
| `failing_rows()` | Optional. The condition that selects a failing row. | When the run loads failing rows, with `qa.FailingRows`. |

The class also declares `rule_type`, the stable name that check IDs start
with, and `revision`, a whole number from 1 that you raise when the decision
changes. The values a rule can ask for are `ir.row_count()`, `ir.count()`,
`ir.count_where()`, `ir.count_invalid()`, `ir.n_unique()`, `ir.minimum()`,
`ir.maximum()` and `ir.mean()`.

## Write a rule that judges rows

This rule requires every value of a column to be greater than zero. It asks
for three counts: the values that are not positive, the missing values, and
the invalid rows, whose value cannot be read as the column's type.

```python
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import quollara as qa
from quollara.core import ir
from quollara.core.rule import Outcome, Rule, Unit
from quollara.runtimes.polars import PolarsRuntime


@dataclass(frozen=True)
class Positive(Rule):
    """Every value of a column is greater than zero; missing values are skipped."""

    rule_type: ClassVar[str] = "positive"
    revision: ClassVar[int] = 1
    column: str

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Returns the values the decision needs, by name."""
        column = ir.col(self.column)
        return {
            "not_positive": ir.count_where(column.le(0)),
            "missing": ir.count_where(column.is_null()),
            "invalid": ir.count_invalid(),
        }

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Decides the outcome from the computed values.

        Args:
            values: Each value from `metrics`, by name.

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
            message=f"{bad} values are not positive",
        )

    def describe(self) -> str:
        """Returns the check in words, as reports show it."""
        return (
            f"{self.column} is greater than zero. "
            f"Rows missing {self.column} are skipped."
        )

    def failing_rows(self) -> ir.Expr:
        """Returns the condition that selects a failing row."""
        return ir.col(self.column).le(0)
```

Use it in a suite like any rule:

```python
orders = qa.sources.InMemory({"quantity": [5, 0, -3, None]}, name="orders")
failures = qa.FailingRows()
result = qa.run(
    qa.Suite("orders", dataset=orders, checks=[Positive("quantity")]),
    runtime=PolarsRuntime(),
    failing_rows=failures,
)
check = result.checks[0]
print(f"Check ID:   {check.check_id}")
print(f"Statement:  {check.statement}")
print(f"Status:     {check.status.value}")
print(f"Observed:   {check.observed}, at most {check.required.maximum}")
print(f"Failing:    {check.failing}")
print(f"Skipped:    {check.skipped}")
print(f"Message:    {check.message}")
print(f"Failing rows:  {failures.for_check(check.check_id).to_pylist()}")
```

```text
Check ID:   positive:quantity
Statement:  quantity is greater than zero. Rows missing quantity are skipped.
Status:     failed
Observed:   2, at most 0
Failing:    2
Skipped:    1
Message:    2 values are not positive
Failing rows:  [{'quantity': 0}, {'quantity': -3}]
```

The check ID is the rule type and the columns the rule reads. The observed
value and the range come from `Outcome.within`, so reports show them beside
the status. `failing=` and `skipped=` count the rows: give both, or neither.
`failing=` must be the number of rows that `failing_rows()` selects, so the
count and the rows you load agree.

## Choose how the outcome decides

`Outcome` has three ways to decide. Prefer the first two: reports then show
the required range beside the observed value.

| Method | Passes when | Example |
| --- | --- | --- |
| `Outcome.within(observed, minimum=, maximum=)` | the value is in the range; both ends are included | a count of at most 0, a share of at least 0.99 |
| `Outcome.near(observed, target, within=)` | the value is within a tolerance of a target | a total near 42.50, within 0.005 |
| `Outcome.passed_if(condition)` | your own `True` or `False` | a decision that is not a range |

Give `unit=Unit.COUNT` for a number of rows or values, and
`unit=Unit.SHARE` for a share from 0 to 1, which reports show as a
percentage. Give `message=` to say what the run found.

## Write a rule about the whole data

Some requirements are about all the rows together. This rule requires the
average of a column to be in a range: a producer that starts to send
quantities in dozens instead of units passes every row check, but moves the
average. The rule has no `failing_rows()` and gives no row counts, because no
single row fails.

```python
@dataclass(frozen=True)
class AverageBetween(Rule):
    """The average of a column is in a range; missing values are left out."""

    rule_type: ClassVar[str] = "average_between"
    revision: ClassVar[int] = 1
    column: str
    low: float
    high: float

    def metrics(self) -> Mapping[str, ir.Agg]:
        """Returns the one value the decision needs: the average."""
        return {"average": ir.mean(ir.col(self.column))}

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        """Passes if the average is in the range."""
        average = values["average"]
        if average is None:
            return Outcome.vacuous_pass(f"no {self.column} to average")
        return Outcome.within(
            average,
            minimum=self.low,
            maximum=self.high,
            message=f"the average {self.column} is {average:.2f}",
        )

    def describe(self) -> str:
        """Returns the check in words, as reports show it."""
        return (
            f"The average {self.column} is between {self.low} and "
            f"{self.high}. Missing values are left out."
        )


in_units = qa.sources.InMemory({"quantity": [2, 4, 3, 1]}, name="orders")
in_dozens = qa.sources.InMemory({"quantity": [24, 48, 36, 12]}, name="orders")
for label, source in [("In units", in_units), ("In dozens", in_dozens)]:
    suite = qa.Suite(
        "orders",
        dataset=source,
        checks=[AverageBetween("quantity", 1, 10)],
    )
    check = qa.run(suite, runtime=PolarsRuntime()).checks[0]
    print(label)
    print(f"  Status:   {check.status.value}")
    print(f"  Message:  {check.message}")
    print(f"  Failing:  {check.failing}")
```

```text
In units
  Status:   passed
  Message:  the average quantity is 2.50
  Failing:  None
In dozens
  Status:   failed
  Message:  the average quantity is 30.00
  Failing:  None
```

A rule about the whole data has no failing rows to count or load:
`check.failing` is `None`. When there is nothing to decide, here no value to
average, `Outcome.vacuous_pass` passes and says why.

## Try a rule before you use it

`qa.testing.evaluate` runs a rule on rows you write, so you can try its
boundaries before it checks real data. For a rule that judges rows, it says
which rows fail and which are skipped, numbered by their position in the
list, from 0.

```python
tried = qa.testing.evaluate(
    Positive("quantity"),
    [{"quantity": 1}, {"quantity": 0}, {"quantity": None}],
)
print(f"Passed:        {tried.passed}")
print(f"Failing rows:  {list(tried.failing)}")
print(f"Skipped rows:  {list(tried.skipped)}")

tried = qa.testing.evaluate(
    AverageBetween("quantity", 1, 10),
    [{"quantity": 10}, {"quantity": 11}],
)
print(f"Average of 10.5 passed:  {tried.passed}")
print(f"Row verdicts:            {list(tried.verdicts) or 'none'}")
```

```text
Passed:        False
Failing rows:  [1]
Skipped rows:  [2]
Average of 10.5 passed:  False
Row verdicts:            none
```

See [Testing checks](testing.md) for more ways to try a check.

## Options and versions

Every rule takes the [check options](checks.md) `name=`, `description=`,
`severity=` and `where=` from the base class, with no code of your own. A
rule that should accept a share of failing rows declares its own field for
it, as the built-in rules do with `mostly=`.

```python
check = Positive(
    "quantity",
    name="quantity_positive",
    severity=qa.Severity.WARN,
    where=ir.col("status").eq("shipped"),
)
print(f"Check ID:   {check.check_id}")
print(f"Statement:  {check.describe()}")
```

```text
Check ID:   quantity_positive
Statement:  For rows where status is 'shipped', quantity is greater than zero. Rows missing quantity are skipped.
```

The check's version is a hash of its definition: the rule type, the revision,
and the values of its fields and expressions, except `name=` and
`description=`. Changing a field value changes the version by itself. Raise `revision` when what the rule decides changes in
a way the fields do not show, such as a change to `evaluate()` or to a
field's default. Rewording and refactoring that keep the meaning need no new
revision.

A rule is a frozen dataclass, and its fields hold plain values: numbers,
text, dates and times, enums, Arrow types, expressions, and lists, tuples,
sets and dicts of them. Its decision must depend only on its fields and the
computed values, never on its name or description.
