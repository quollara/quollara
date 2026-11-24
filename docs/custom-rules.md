# Custom rules

When neither a built-in rule nor `Satisfies` says what you need, write a rule
of your own. A rule is a frozen dataclass that asks for aggregations and
decides from their values. Quollara computes them on any runtime, together
with every other check.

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
        column = ir.col(self.column)
        return {
            "not_positive": ir.count_where(column.le(0)),
            "missing": ir.count_where(column.is_null()),
        }

    def failing_rows(self) -> ir.Expr:
        return ir.col(self.column).le(0)

    def evaluate(self, values: Mapping[str, Any]) -> Outcome:
        bad, missing = values["not_positive"], values["missing"]
        return Outcome.within(
            bad,
            maximum=0,
            unit=Unit.COUNT,
            failing=bad,
            skipped=missing,
            missing_columns=[self.column] if missing else [],
            message=f"{bad} values are not positive",
        )

    def describe(self) -> str:
        return (
            f"{self.column} is greater than zero. "
            f"Rows missing {self.column} are skipped."
        )


orders = qa.sources.InMemory({"quantity": [5, 0, None]}, name="orders")
check = qa.run(
    qa.Suite("orders", dataset=orders, checks=[Positive("quantity")]),
    runtime=PolarsRuntime(),
).checks[0]
print(check.check_id, check.status.value, check.failing, check.skipped)
```

```text
positive:quantity failed 1 1
```

## Deciding

In `describe()`, say what your rule requires and how it handles a missing
value. Quollara adds the check's `where=` condition when someone calls this
method, previews the rule, or reads its statement in a run record.

`Outcome.within()` decides by a range, so reports show the range beside the
observed value, here `≤ 0`. `Outcome.passed_if()` takes any other condition.
For a numeric target with an absolute tolerance, use
`Outcome.near(average, 61800666026.49, within=0.005)`, which builds the
inclusive range `61800666026.485 to 61800666026.495` from the numbers' decimal
text. Neither `Outcome.within()` nor an equality comparison adds a tolerance
of its own.

A rule that judges rows one by one gives `failing=` and `skipped=` together on
its outcome, with `missing_columns=` for the skipped rows, so a run can count
the rows that passed, and reports show skipped rows as they do for the
built-in rules. A rule that gives neither decides from an aggregate.

A rule's metrics never read a row on which one of its expressions fails; the
run counts those rows itself. To judge them as the built-in rules do, add
`"invalid": ir.count_invalid()` to the metrics, and count them in the share's
denominator.

Expressions compare with methods: `.eq()`, `.ne()`, `.lt()`, `.le()`, `.gt()`
and `.ge()`. Python's `==` compares two expressions as objects and gives a
bool, so a suite refuses a rule built with it, and says to use `.eq()`.

## Versions

Each rule class declares its own `revision`, a whole number from 1, as
`Positive` does with `revision: ClassVar[int] = 1`. Raise it when what the rule
decides changes in a way its fields and expressions do not show, such as its
`evaluate()` or a field's default. A new field value or expression changes the
check's version by itself, and rewording or refactoring that keeps the meaning
needs nothing. A subclass declares its own revision, even a subclass of a
built-in rule.

Fields hold plain values: bool, int, float, Decimal, str, dates and times,
enums, Arrow types, and lists, tuples, sets and dicts of them, or IR. A suite
refuses anything else when it is created, before reading data, and says which
check and field, as in `checks[0] (not_null:quantity): mostly is of type
numpy.float64, which a check's definition cannot record.` Convert such a value
first, as with `float(x)`.

A suite records each check's definition when it is created. If a check changes
afterwards, such as a list it holds, the run stops before reading, with an
`invalid_definition` error that names the check and says to create the suite
again.
