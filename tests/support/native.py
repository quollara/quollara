"""Portable native SQL fixtures shared by distributed-runtime conformance."""

import math
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

from quollara.core import ir

ROWS: list[dict[str, Any]] = [
    {
        "sku": "A",
        "status": "paid",
        "active": False,
        "n": 2**63 - 1,
        "other": 1,
        "f": math.nan,
        "g": 1e308,
        "amount": Decimal("1.10"),
        "dates": "2024-02-29",
        "created": date(2024, 2, 29),
        "ts": datetime(2024, 2, 29, 12, tzinfo=UTC),
        "local": datetime(2024, 2, 29, 12),
        "clock": time(12),
    },
    {
        "sku": "A",
        "status": "new",
        "active": False,
        "n": 0,
        "other": 1,
        "f": math.nan,
        "g": 1e308,
        "amount": Decimal("1.10"),
        "dates": "2023-02-29",
        "created": None,
        "ts": None,
        "local": None,
        "clock": None,
    },
    {
        "sku": "B",
        "status": "paid",
        "active": True,
        "n": -1,
        "other": 1,
        "f": -math.inf,
        "g": -1e308,
        "amount": None,
        "dates": "2024-2-29",
        "created": None,
        "ts": None,
        "local": None,
        "clock": None,
    },
    {
        "sku": "B",
        "status": "paid",
        "active": None,
        "n": 1,
        "other": 1,
        "f": None,
        "g": 0.0,
        "amount": Decimal("2.20"),
        "dates": None,
        "created": None,
        "ts": None,
        "local": None,
        "clock": None,
    },
]


def expressions() -> list[ir.Expr]:
    c = ir.col
    values: list[ir.Expr] = [
        ir.lit(True),
        ir.lit(False),
        ~c("active"),
        c("active") & ~c("active"),
        c("active") | ~c("active"),
        c("active").is_null(),
        c("f").near(c("f"), within=0),
        c("g").near(1e308, within=1),
        c("f").is_in([]),
        c("f").is_in([-math.inf, 0.0]),
        c("sku").is_in(["A", "x"]),
        c("sku").between("A", "B"),
        c("f").between(-math.inf, math.inf),
        c("sku").matches("^[AB]$"),
        c("dates").is_valid_date(),
        c("sku").str_len().eq(1),
        ir.is_duplicated(c("f")),
        ir.is_duplicated(c("sku"), c("active")),
        ir.is_duplicated(ir.is_duplicated(c("sku"))),
        ir.is_duplicated(ir.lit(7)),
        ir.count_true(c("active"), c("f").is_null()).eq(1),
        ir.count_true().eq(0),
        (c("amount") + c("amount")).ge(Decimal("2.20")),
        (c("g") + c("g")).eq(math.inf),
        c("created").eq(date(2024, 2, 29)),
        c("ts").eq(datetime(2024, 2, 29, 12, tzinfo=UTC)),
        c("local").eq(datetime(2024, 2, 29, 12)),
        c("clock").eq(time(12)),
    ]
    for op in ir.CompareOp:
        for column, literal in (
            ("f", 0.0),
            ("n", 0),
            ("amount", Decimal("1.10")),
            ("active", True),
            ("sku", "A"),
        ):
            values.append(ir.Compare(op, c(column), ir.lit(literal)))
        values.append(ir.Compare(op, c("f"), c("f")))
    return values
