"""Run a plan in PostgreSQL, on one read-only transaction's snapshot."""

from __future__ import annotations

from contextlib import AbstractContextManager

from quollara.core import ir
from quollara.core.dataset import Dataset
from quollara.core.runtime import Execution
from quollara.runtimes._sql.execution import SqlEngine, bind
from quollara.runtimes.postgres._dialect import PostgreSQLDialect

_ENGINE = SqlEngine(
    name="postgres",
    title="PostgreSQL",
    dialect=PostgreSQLDialect(),
    hint="Select a PostgreSQL table or view with qa.sources.PostgreSQL.",
)


class PostgreSQLRuntime:
    """Computes checks inside PostgreSQL, on a table or view.

    The source holds one read-only REPEATABLE READ transaction, so every
    query of a run reads the same rows. Only the checks' results and the
    failing rows asked for leave PostgreSQL.
    """

    @property
    def name(self) -> str:
        """The runtime's name in results."""
        return _ENGINE.name

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        """Accepts a PostgreSQL table without connecting.

        Args:
            dataset: A table from ``qa.sources.PostgreSQL``.
            where: The condition that selects the rows to check, or None.

        Raises:
            UnsupportedDatasetError: If the dataset is not a PostgreSQL table.
        """
        return bind(_ENGINE, dataset, where)
