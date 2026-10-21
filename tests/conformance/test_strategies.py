import pyarrow as pa
import pytest
from hypothesis import given

from quollara.core import ir, typecheck
from quollara.core.errors import IRTypeError

from .strategies import (
    aggregations,
    incomparable,
    tables,
)


class TestStrategies:
    @given(table=tables(), metric=aggregations)
    def test_generated_metrics_are_well_typed(
        self, table: pa.Table, metric: ir.Agg
    ) -> None:
        assert isinstance(typecheck.check(metric, table.schema), typecheck.TypeFamily)

    @given(table=tables(), expression=incomparable())
    def test_incomparable_generator_never_draws_an_accepted_literal(
        self, table: pa.Table, expression: ir.Expr
    ) -> None:
        with pytest.raises(IRTypeError):
            typecheck.check(expression, table.schema)
