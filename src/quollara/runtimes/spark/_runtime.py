"""Run a plan on one native Spark read, with deferred evidence transfer."""

from __future__ import annotations

from contextlib import AbstractContextManager

from quollara.core import ir
from quollara.core.dataset import Dataset
from quollara.core.runtime import Execution
from quollara.runtimes._sql.execution import SqlEngine, bind
from quollara.runtimes.spark._dialect import SparkDialect

_ENGINE = SqlEngine(
    name="spark",
    title="Spark",
    dialect=SparkDialect(),
    hint="Create a Spark DataFrame outside Quollara.",
)


class SparkRuntime:
    """Compute checks in Spark on a native batch DataFrame.

    The source holds a stable server-side read. Only scalar results and the
    requested failing rows leave Spark. Evidence limits use one run-local
    order; the source's optional ordering makes that order reproducible.
    """

    @property
    def name(self) -> str:
        """Runtime name recorded in results."""
        return _ENGINE.name

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        """Accepts a Spark SQL capability without reading or authenticating.

        Args:
            dataset: A dataset exposing a native Spark relation.
            where: The condition that selects the rows to check, or None.

        Returns:
            A context holding the source's stable read through failing-row transfer.

        Raises:
            UnsupportedDatasetError: If the dataset has no Spark SQL read.
        """
        return bind(_ENGINE, dataset, where)
