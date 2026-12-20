"""Quollara helps data teams and AI agents manage data quality over time.

Example:
    ```python
    import quollara as qa
    from quollara.runtimes.polars import PolarsRuntime

    suite = qa.Suite(
        "orders",
        dataset=qa.sources.InMemory(df, name="orders"),
        checks=[qa.rules.NotNull("order_id")],
    )
    result = qa.run(suite, runtime=PolarsRuntime())
    qa.report.show(result)  # a table of every check, in the terminal or notebook
    result.raise_for_failures()

    failures = qa.FailingRows()
    qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
    failures.all()  # every failing row once, with the checks it failed
    ```
"""

from quollara import (
    delivery,
    formats,
    layouts,
    records,
    report,
    rules,
    sources,
    testing,
)
from quollara._version import __version__
from quollara.api import FailingRows, Suite, run
from quollara.core.definition import CheckDefinition
from quollara.core.delivery import Delivery, Schema
from quollara.core.errors import (
    ChecksFailedError,
    ErrorType,
    MissingDependencyError,
    QuollaraError,
    SuiteDefinitionError,
)
from quollara.core.missing import EMPTY, NAN, Kind, Missing
from quollara.core.result import (
    CheckResult,
    Column,
    Consistency,
    DeliveryDefinition,
    DeliveryResult,
    DeliveryStep,
    EngineJob,
    ErrorInfo,
    FingerprintCovers,
    FingerprintKind,
    RunResult,
    SchemaMismatch,
    Severity,
    SourceFile,
    SourceInfo,
    SourceKind,
    Status,
    Step,
)

__all__ = [
    "EMPTY",
    "NAN",
    "CheckDefinition",
    "CheckResult",
    "ChecksFailedError",
    "Column",
    "Consistency",
    "Delivery",
    "DeliveryDefinition",
    "DeliveryResult",
    "DeliveryStep",
    "EngineJob",
    "ErrorInfo",
    "ErrorType",
    "FailingRows",
    "FingerprintCovers",
    "FingerprintKind",
    "Kind",
    "Missing",
    "MissingDependencyError",
    "QuollaraError",
    "RunResult",
    "Schema",
    "SchemaMismatch",
    "Severity",
    "SourceFile",
    "SourceInfo",
    "SourceKind",
    "Status",
    "Step",
    "Suite",
    "SuiteDefinitionError",
    "__version__",
    "delivery",
    "formats",
    "layouts",
    "records",
    "report",
    "rules",
    "run",
    "sources",
    "testing",
]
