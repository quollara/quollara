"""Quollara: define and run data-quality checks on any data source.

Example::

    import quollara as qa

    suite = qa.Suite(
        "business_licences",
        dataset=qa.sources.InMemory(df, name="licences"),
        checks=[qa.rules.NotNull("Licence No.")],
    )
    result = qa.run(suite)
    result.raise_for_failures()

    failures = qa.export.Memory()
    qa.run(suite, failing_rows=failures)
    failures.all()  # every failing row once, with the checks it failed
"""

from quollara import export, patterns, rules, sources
from quollara._version import __version__
from quollara.api import Suite, run
from quollara.core.errors import ChecksFailedError, QuollaraError, SuiteDefinitionError
from quollara.core.result import CheckResult, RunResult, Severity, Status

__all__ = [
    "CheckResult",
    "ChecksFailedError",
    "QuollaraError",
    "RunResult",
    "Severity",
    "Status",
    "Suite",
    "SuiteDefinitionError",
    "__version__",
    "export",
    "patterns",
    "rules",
    "run",
    "sources",
]
