"""Public entry points and the composition root.

This is the only module that wires sources, rules, runtimes, and reporting
together. Every other package depends on ``quollara.core`` alone.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import KW_ONLY, dataclass
from datetime import UTC, datetime
from typing import assert_never

from quollara._version import __version__
from quollara.core.dataset import Dataset
from quollara.core.errors import ExecutionError, SourceError, SuiteDefinitionError
from quollara.core.result import CheckResult, RunResult, Severity, Status
from quollara.core.rule import Outcome, Rule
from quollara.core.runtime import ComputeResult, Plan, Runtime
from quollara.runtimes.polars import PolarsRuntime


@dataclass(frozen=True, eq=False)
class Suite:
    """A named set of checks to run against one dataset.

    The checks are validated when the suite is created, so definition
    mistakes fail before any data is read.

    Example::

        suite = qa.Suite(
            "business_licences",
            dataset=qa.sources.InMemory(df, name="licences"),
            checks=[qa.rules.NotNull("Licence No.")],
        )

    Attributes:
        name: Suite name, used in results and reports.
        dataset: The dataset to check.
        checks: The checks to run, in order, stored as a tuple.
    """

    name: str
    _: KW_ONLY
    dataset: Dataset
    checks: Sequence[Rule]

    def __post_init__(self) -> None:
        """Validates the suite and stores its checks as a tuple.

        Raises:
            ValueError: If ``name`` is empty.
            TypeError: If an item in ``checks`` is not a ``Rule``.
            SuiteDefinitionError: If a check cannot build its metrics or its
                description, or two checks have the same ID.
        """
        if not self.name:
            raise ValueError("suite name must be a non-empty string")
        checks = tuple(self.checks)
        object.__setattr__(self, "checks", checks)

        first_index: dict[str, int] = {}
        for index, check in enumerate(checks):
            if not isinstance(check, Rule):
                raise TypeError(
                    f"checks[{index}] is a {type(check).__name__}, not a Rule"
                )
            check_id = _defined_id(check, index)
            if check_id in first_index:
                raise SuiteDefinitionError(
                    f"duplicate check ID {check_id!r} "
                    f"(checks[{first_index[check_id]}] and checks[{index}]); "
                    "give one of them a name="
                )
            first_index[check_id] = index


def run(suite: Suite, *, runtime: Runtime | None = None) -> RunResult:
    """Runs every check in a suite against its dataset.

    The runtime computes the metrics of all checks in a single pass. Each
    check's rule then decides from the computed values whether the data
    satisfied it.

    Args:
        suite: The suite to run.
        runtime: The runtime that computes metrics. Defaults to a new
            :class:`~quollara.runtimes.polars.PolarsRuntime`.

    Returns:
        The result of every check, in suite order. If the dataset cannot be
        read, or the runtime fails as a whole, every check has status
        ``ERROR`` with the reason; nothing is raised.
    """
    runtime = runtime if runtime is not None else PolarsRuntime()
    started_at = _utc_now()
    plan = Plan(
        metrics={
            _key(index, name): metric
            for index, check in enumerate(suite.checks)
            for name, metric in check.metrics().items()
        }
    )

    computed: ComputeResult | None = None
    try:
        computed = runtime.compute(suite.dataset, plan)
    except (SourceError, ExecutionError) as exc:
        checks = tuple(_errored(check, str(exc)) for check in suite.checks)
    else:
        checks = tuple(
            _check_result(index, check, computed)
            for index, check in enumerate(suite.checks)
        )

    return RunResult(
        run_id=str(uuid.uuid4()),
        suite=suite.name,
        dataset=suite.dataset.name,
        runtime=runtime.name,
        quollara_version=__version__,
        started_at=started_at,
        finished_at=_utc_now(),
        row_count=computed.row_count if computed is not None else None,
        checks=checks,
    )


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _key(index: int, metric_name: str) -> str:
    # The check's position is unique and contains no ".", so keys from
    # different checks cannot collide, whatever their metric names are.
    return f"{index}.{metric_name}"


def _defined_id(check: Rule, index: int) -> str:
    try:
        check.describe()
        return check.check_id
    except Exception as exc:
        raise SuiteDefinitionError(
            f"checks[{index}] ({check.rule_type}) could not be defined: "
            f"{type(exc).__name__}: {exc}"
        ) from exc


def _check_result(index: int, check: Rule, computed: ComputeResult) -> CheckResult:
    keys = {name: _key(index, name) for name in check.metrics()}
    errors = [computed.errors[key] for key in keys.values() if key in computed.errors]
    if errors:
        return _errored(check, "; ".join(dict.fromkeys(errors)))

    values = {name: computed.values[key] for name, key in keys.items()}
    try:
        outcome = check.evaluate(values)
    except Exception as exc:
        return _errored(check, f"evaluate raised {type(exc).__name__}: {exc}")
    if not isinstance(outcome, Outcome):
        kind = type(outcome).__name__
        return _errored(check, f"evaluate returned {kind}, not an Outcome")

    return CheckResult(
        check_id=check.check_id,
        rule_type=check.rule_type,
        description=check.describe(),
        columns=check.referenced_columns,
        severity=check.severity,
        status=Status.PASSED if outcome.passed else _violation(check.severity),
        observed=outcome.observed,
        expected=outcome.expected,
        failing_count=outcome.failing_count,
        message=outcome.message,
    )


def _violation(severity: Severity) -> Status:
    match severity:
        case Severity.ERROR:
            return Status.FAILED
        case Severity.WARN:
            return Status.WARNED
        case _:
            assert_never(severity)


def _errored(check: Rule, error: str) -> CheckResult:
    return CheckResult(
        check_id=check.check_id,
        rule_type=check.rule_type,
        description=check.describe(),
        columns=check.referenced_columns,
        severity=check.severity,
        status=Status.ERROR,
        error=error,
    )
