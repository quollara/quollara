"""A suite of many checks, whose failing rows each SQL engine must return.

From the 0.1.0 acceptance test: the SQL compiler's generated names grew with
every check, so past some number of checks they no longer fit an engine's
limit on a name's length. PostgreSQL cut them to one name; the others refuse
a name too long. Every engine is compared with the Polars runtime on the same
rows.
"""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pyarrow as pa

import quollara as qa
from quollara.core.dataset import Dataset
from quollara.core.runtime import Runtime
from quollara.runtimes.polars import PolarsRuntime

NAMES = ("rid", "a", "b", "c", "d", "e", "f", "g", "h", "i")

_MONEY = pa.decimal128(12, 2)
_TYPES = (*[pa.int32()] * 3, *[pa.string()] * 2, *[pa.date32()] * 2, *[_MONEY] * 3)

ROWS: list[tuple[Any, ...]] = [
    (
        n,
        None if n % 7 == 0 else n,
        n % 13,
        "x" if n % 5 == 0 else "ok",
        "abc " if n % 9 == 0 else "abc",
        date(2026, 1, 1) + timedelta(days=n),
        date(2026, 1, 1) + timedelta(days=n % 40),
        Decimal(n),
        Decimal(n % 11),
        Decimal(n + n % 3),
    )
    for n in range(1, 301)
]

_RULES = [
    qa.rules.NotNull("a"),
    qa.rules.Unique("b"),
    qa.rules.InSet("c", ["ok"]),
    qa.rules.NotInSet("c", ["x"]),
    qa.rules.Between("b", 0, 10),
    qa.rules.LengthBetween("d", 1, 3),
    qa.rules.ColumnsAscending(["f", "e"]),
    qa.rules.ColumnsEqual(["g", "i"]),
    qa.rules.SumEquals(["g", "h"], "i"),
    qa.rules.AllOrNone(["a", "c"]),
    qa.rules.Absent("a"),
    qa.rules.Between("g", 0, 100),
    qa.rules.Between("h", 0, 5),
    qa.rules.NotNull("rid"),
    qa.rules.InSet("d", ["abc"]),
]

# 120 checks: under the old names, enough for every engine tested live to
# lose the failing rows (PostgreSQL past about a dozen checks, SQL Server
# past about 40, MySQL between 60 and 120).
CHECKS = [
    dataclasses.replace(rule, name=f"check_{number}")
    for number, rule in enumerate(_RULES * 8)
]


def failing_rows_differ(dataset: Dataset, runtime: Runtime) -> list[str]:
    """Runs the suite on ``dataset`` and on the same rows in Polars.

    Returns:
        The checks whose failing rows, by ``rid``, differ between the two;
        empty if none does. Fails first if the engine's run has an error.
    """
    found = qa.FailingRows(limit=100)
    result = qa.run(
        qa.Suite("large", dataset=dataset, checks=CHECKS),
        runtime=runtime,
        failing_rows=found,
    )
    assert result.error is None, result.error
    assert sum(check.failing or 0 for check in result.checks) > 0
    columns = [[row[index] for row in ROWS] for index in range(len(NAMES))]
    table = pa.table(
        [pa.array(v, kind) for v, kind in zip(columns, _TYPES, strict=True)],
        names=list(NAMES),
    )
    expected = qa.FailingRows(limit=100)
    qa.run(
        qa.Suite("large", dataset=qa.sources.InMemory(table), checks=CHECKS),
        runtime=PolarsRuntime(),
        failing_rows=expected,
    )
    return [
        check.check_id
        for check in result.checks
        if found.for_check(check.check_id).column("rid").to_pylist()
        != expected.for_check(check.check_id).column("rid").to_pylist()
    ]
