"""Quollara: define and run data-quality checks on any data source.

Example::

    import quollara as qa

    suite = qa.Suite(
        "orders",
        dataset=qa.sources.InMemory(df, name="orders"),
        checks=[qa.rules.NotNull("order_id")],
    )
    result = qa.run(suite)
    qa.report.show(result)  # a table of every check, in the terminal or notebook
    result.raise_for_failures()

    failures = qa.export.Memory()
    qa.run(suite, failing_rows=failures)
    failures.all()  # every failing row once, with the checks it failed
"""

from quollara import export, formats, report, rules, sources, testing
from quollara._version import __version__
from quollara.api import Suite, run
from quollara.core.errors import (
    ChecksFailedError,
    MissingDependencyError,
    QuollaraError,
    SuiteDefinitionError,
)
from quollara.core.result import (
    CheckResult,
    FailingRowsResult,
    RunResult,
    Severity,
    SnapshotInfo,
    Status,
)

__all__ = [
    "CheckResult",
    "ChecksFailedError",
    "FailingRowsResult",
    "MissingDependencyError",
    "QuollaraError",
    "RunResult",
    "Severity",
    "SnapshotInfo",
    "Status",
    "Suite",
    "SuiteDefinitionError",
    "__version__",
    "export",
    "formats",
    "report",
    "rules",
    "run",
    "sources",
    "testing",
]
