"""Native Trino fixtures seeded explicitly outside the SDK."""

import os
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import pytest

from quollara.sources.trino import Trino, TrinoTable
from support.sql import ScriptedDataset


@pytest.fixture(scope="module")
def trino_connect() -> Callable[[], Any]:
    """Connect to an explicitly configured disposable test cluster."""
    from trino.dbapi import connect

    host = os.environ.get("QUOLLARA_TRINO_HOST")
    if not host:
        pytest.skip("set QUOLLARA_TRINO_HOST for live Trino tests")

    def factory() -> Any:
        return connect(  # type: ignore[no-untyped-call]
            host=host,
            port=int(os.environ.get("QUOLLARA_TRINO_PORT", "18080")),
            user="quollara_tests",
            timezone="UTC",
            request_timeout=30,
            max_attempts=1,
            legacy_prepared_statements=False,
        )

    with factory() as connection:
        cursor = connection.cursor()
        for name in ("quollara_tests", "quollara_work"):
            cursor.execute(f"CREATE SCHEMA IF NOT EXISTS memory.{name}").fetchall()
        cursor.close()
    return factory


@contextmanager
def native_table(
    connect: Callable[[], Any],
    declaration: str,
    rows: Sequence[Sequence[Any]],
    *,
    order_by: Sequence[str] = (),
) -> Iterator[TrinoTable]:
    """Create and drop a uniquely named native fixture with declared types."""
    name = "test_" + uuid.uuid4().hex
    with connect() as connection:
        cursor = connection.cursor()
        try:
            cursor.execute(
                f"CREATE TABLE memory.quollara_tests.{name} ({declaration})"
            ).fetchall()
            if rows:
                placeholders = ", ".join(
                    "(" + ",".join("?" for _ in row) + ")" for row in rows
                )
                cursor.execute(
                    f"INSERT INTO memory.quollara_tests.{name} VALUES {placeholders}",
                    [value for row in rows for value in row],
                ).fetchall()
            yield Trino(
                connect=connect,
                working_catalog="memory",
                working_schema="quollara_work",
            ).table(name, catalog="memory", schema="quollara_tests", order_by=order_by)
        finally:
            cursor.execute(
                f"DROP TABLE IF EXISTS memory.quollara_tests.{name}"
            ).fetchall()
            cursor.close()


class ScriptedTrinoDataset(ScriptedDataset):
    """A remote boundary for runtime tests, keeping compilation and execution real."""

    dialect = "trino"
