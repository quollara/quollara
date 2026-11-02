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

    failures = qa.FailingRows()
    qa.run(suite, failing_rows=failures)
    failures.all()  # every failing row once, with the checks it failed
"""

from quollara import formats, records, report, rules, sources, testing
from quollara._version import __version__
from quollara.api import FailingRows, Suite, run
from quollara.core.definition import CheckDefinition
from quollara.core.errors import (
    ChecksFailedError,
    ErrorType,
    MissingDependencyError,
    QuollaraError,
    SuiteDefinitionError,
)
from quollara.core.result import (
    CheckResult,
    Consistency,
    EngineJob,
    ErrorInfo,
    FingerprintCovers,
    FingerprintKind,
    RunResult,
    Severity,
    SnapshotInfo,
    SourceKind,
    Status,
    Step,
)

__all__ = [
    "CheckDefinition",
    "CheckResult",
    "ChecksFailedError",
    "Consistency",
    "EngineJob",
    "ErrorInfo",
    "ErrorType",
    "FailingRows",
    "FingerprintCovers",
    "FingerprintKind",
    "MissingDependencyError",
    "QuollaraError",
    "RunResult",
    "Severity",
    "SnapshotInfo",
    "SourceKind",
    "Status",
    "Step",
    "Suite",
    "SuiteDefinitionError",
    "__version__",
    "formats",
    "records",
    "report",
    "rules",
    "run",
    "sources",
    "testing",
]
