"""Run a plan in Snowflake, on one read pinned through Time Travel."""

from __future__ import annotations

from contextlib import AbstractContextManager

from quollara.core import ir
from quollara.core.dataset import Dataset
from quollara.core.runtime import Execution
from quollara.runtimes._sql.execution import SqlEngine, bind
from quollara.runtimes.snowflake._dialect import SnowflakeDialect

_ENGINE = SqlEngine(
    name="snowflake",
    title="Snowflake",
    dialect=SnowflakeDialect(),
    hint="Select a Snowflake table with qa.sources.Snowflake.",
)


class SnowflakeRuntime:
    """Computes checks inside Snowflake, on a table at one moment.

    The source pins the read through Time Travel, so every query of a run
    reads the same rows. Only the checks' results and the failing rows asked
    for leave Snowflake; the queries run on the connection's warehouse.
    """

    @property
    def name(self) -> str:
        """The runtime's name in results."""
        return _ENGINE.name

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        """Accepts a Snowflake table without connecting.

        Args:
            dataset: A table from ``qa.sources.Snowflake``.
            where: The condition that selects the rows to check, or None.

        Raises:
            UnsupportedDatasetError: If the dataset is not a Snowflake table.
        """
        return bind(_ENGINE, dataset, where)
