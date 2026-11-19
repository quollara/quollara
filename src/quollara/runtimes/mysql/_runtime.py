"""Run a plan in MySQL, on one consistent-snapshot transaction."""

from __future__ import annotations

from contextlib import AbstractContextManager

from quollara.core import ir
from quollara.core.dataset import Dataset
from quollara.core.runtime import Execution
from quollara.runtimes._sql.execution import SqlEngine, bind
from quollara.runtimes.mysql._dialect import MySQLDialect

_ENGINE = SqlEngine(
    name="mysql",
    title="MySQL",
    dialect=MySQLDialect(),
    hint="Select a MySQL table or view with qa.sources.MySQL.",
)


class MySQLRuntime:
    """Computes checks inside MySQL, on an InnoDB table or a view.

    The source holds one read-only consistent-snapshot transaction, so every
    query of a run reads the same rows. Only the checks' results and the
    failing rows asked for leave MySQL.
    """

    @property
    def name(self) -> str:
        """The runtime's name in results."""
        return _ENGINE.name

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        """Accepts a MySQL table without connecting.

        Args:
            dataset: A table from ``qa.sources.MySQL``.
            where: The condition that selects the rows to check, or None.

        Raises:
            UnsupportedDatasetError: If the dataset is not a MySQL table.
        """
        return bind(_ENGINE, dataset, where)
