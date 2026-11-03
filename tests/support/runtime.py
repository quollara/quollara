"""Runtimes for tests, and computing a plan through a runtime's binding."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, replace
from typing import Any

import pyarrow as pa
import pytest
from hypothesis import assume

from quollara.core import ir, typecheck
from quollara.core.capture import CapturedRows, FailingRows
from quollara.core.dataset import Dataset, SnapshotDataset
from quollara.core.errors import QuollaraError
from quollara.core.result import SnapshotInfo
from quollara.core.runtime import (
    ComputeResult,
    Execution,
    InvalidValues,
    Plan,
    Runtime,
)
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources import InMemory


@dataclass(frozen=True)
class Computed:
    """What a runtime computed for a plan, with its failing rows transferred."""

    row_count: int
    values: Mapping[str, Any]
    errors: Mapping[str, QuollaraError]
    failing_rows: FailingRows | None


def compute(
    runtime: Runtime,
    data: pa.Table | Dataset,
    plan: Plan,
    where: ir.Expr | None = None,
) -> Computed:
    """Binds the data, reads it, and computes the plan on it, as a run does.

    The plan is type-checked against what was read before the runtime sees
    it, so type errors carry the checker's message, as in a run. The result
    is returned after the binding ends. Failing rows are transferred inside
    the binding, as a run does, so every runtime's rows stay readable
    afterwards.

    Args:
        runtime: The runtime under test.
        data: A dataset, or a table to check as an in-memory dataset.
        plan: What to compute.
        where: The condition that selects the rows to read, as a suite's.
    """
    dataset = InMemory(data) if isinstance(data, pa.Table) else data
    with runtime.bind(dataset, where) as execution:
        checked = typecheck.check_plan(plan, execution.schema)
        result = checked.completed(execution.compute(checked.plan))
        captured = result.failing_rows
        return Computed(
            result.row_count,
            result.values,
            result.errors,
            None if captured is None else captured.materialize(),
        )


Storage = Callable[[pa.DataType], pa.DataType | None]
"""The type an engine stores an Arrow type as, or None if it holds no such data."""

Loader = Callable[[pa.Table], AbstractContextManager[Dataset]]
"""Creates a native table holding an Arrow table's rows, and drops it after."""


class NativeRuntime:
    """A SQL runtime under test, reading each table natively in its engine.

    The shared conformance suite gives runtimes Arrow tables. This loads each
    one into the engine, outside the SDK, and binds the runtime to the native
    table, as a run does. A loaded column keeps its values but can change its
    storage type, such as a large string to a string, and a loader can add a
    column that orders the rows; failing rows come back with the original
    columns and types. Data the engine cannot hold, and operations the
    runtime refuses, skip the test with the reason.
    """

    def __init__(
        self,
        runtime: Runtime,
        load: Loader,
        storage: Storage,
        unsupported: tuple[type[ir.Node], ...] = (),
        narrow: Callable[[pa.Table], pa.Table] = lambda table: table,
    ) -> None:
        """Pairs a runtime with how its engine stores test data.

        Args:
            runtime: The SQL runtime under test.
            load: Creates and drops native tables for this engine.
            storage: The engine's storage type for each Arrow type.
            unsupported: Nodes the runtime reports as unsupported.
            narrow: Replaces generated values of a held type that the engine
                cannot store, such as NaN where floats cannot hold it.
        """
        self._runtime = runtime
        self._load = load
        self._storage = storage
        self.unsupported = unsupported
        self.narrow = narrow

    @property
    def name(self) -> str:
        return self._runtime.name

    def holds(self, dtype: pa.DataType) -> bool:
        """Whether the engine can store values of this type."""
        return self._storage(dtype) is not None

    def stores(self, dtype: pa.DataType) -> pa.DataType | None:
        """The type the engine stores values of this type as, or None."""
        return self._storage(dtype)

    def holds_literal(self, value: ir.LiteralValue) -> bool:
        """Whether the engine can store a literal's value."""
        try:
            dtype = pa.scalar(value).type
        except (OverflowError, pa.ArrowException):
            return True  # an integer beyond Int64, which SQL reads as a decimal
        return self.holds(dtype)

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        if not isinstance(dataset, SnapshotDataset):
            return self._runtime.bind(dataset, where)
        return self._loaded(dataset, where)

    @contextmanager
    def _loaded(
        self, dataset: SnapshotDataset, where: ir.Expr | None
    ) -> Iterator[Execution]:
        table = dataset.snapshot().table
        stored = []
        for field in table.schema:
            dtype = self._storage(field.type)
            if dtype is None:
                pytest.skip(f"{self.name} cannot hold {field.type} values")
            stored.append(pa.field(field.name, dtype))
        try:
            native = table.cast(pa.schema(stored), safe=True)
        except (pa.ArrowInvalid, pa.ArrowNotImplementedError) as exc:
            pytest.skip(f"{self.name} cannot hold these values: {exc}")
        with (
            self._load(native) as loaded,
            self._runtime.bind(loaded, where) as execution,
        ):
            yield _NativeExecution(execution, table.schema, self)


class _NativeExecution:
    def __init__(
        self, execution: Execution, schema: pa.Schema, runtime: NativeRuntime
    ) -> None:
        self._execution = execution
        self._schema = schema
        self._runtime = runtime

    @property
    def schema(self) -> pa.Schema:
        return self._execution.schema

    @property
    def snapshot(self) -> SnapshotInfo:
        return self._execution.snapshot

    @property
    def invalid_values(self) -> Mapping[str, InvalidValues]:
        return self._execution.invalid_values

    def compute(self, plan: Plan) -> ComputeResult:
        nodes = [*plan.metrics.values(), *plan.failing_rows.values()]
        for node in (
            n for root in [*nodes, *plan.scopes.values()] for n in ir.walk(root)
        ):
            if isinstance(node, self._runtime.unsupported):
                pytest.skip(
                    f"{self._runtime.name} does not support {type(node).__name__}"
                )
        result = self._execution.compute(plan)
        if result.failing_rows is None:
            return result
        return replace(
            result, failing_rows=_Restored(result.failing_rows, self._schema)
        )


class _Restored:
    """Pending rows that come back with the source table's columns and types.

    A loader can add a column that orders the rows; it is not returned.
    """

    def __init__(self, pending: CapturedRows, schema: pa.Schema) -> None:
        self._pending = pending
        self._schema = schema

    @property
    def counts(self) -> Mapping[str, int]:
        return self._pending.counts

    def materialize(self) -> FailingRows:
        rows = self._pending.materialize()
        restored = rows.rows.select(self._schema.names).cast(self._schema, safe=True)
        return FailingRows(restored, rows.indices)


def holdable(runtime: Runtime, table: pa.Table, *parts: ir.Node | Plan) -> pa.Table:
    """Narrows a generated example to what the runtime under test can hold.

    Polars holds every example. For an engine, this drops the columns it
    cannot store and replaces values it cannot store, and Hypothesis discards
    the example if a node reads a dropped column, has a literal of a type the
    engine cannot store, or uses an operation the runtime refuses.

    Args:
        runtime: The runtime under test.
        table: A generated table.
        parts: The generated expressions, or plans, to compute on it.

    Returns:
        The table without the columns the engine cannot store, with Float32
        columns as Float64 where the engine stores them so: float rounding
        depends on the type, so the reference judges what the engine holds.
    """
    if not isinstance(runtime, NativeRuntime):
        return table
    nodes = [
        node
        for part in parts
        for node in (
            [*part.metrics.values(), *part.failing_rows.values(), *part.scopes.values()]
            if isinstance(part, Plan)
            else [part]
        )
    ]
    held = [field.name for field in table.schema if runtime.holds(field.type)]
    assume(set(ir.referenced_columns(*nodes)) <= set(held))
    for node in (node for root in nodes for node in ir.walk(root)):
        assume(not isinstance(node, runtime.unsupported))
        if isinstance(node, ir.Lit):
            assume(runtime.holds_literal(node.value))
    narrowed = runtime.narrow(table.select(held))
    widened = [
        field.with_type(pa.float64())
        if pa.types.is_float32(field.type)
        and runtime.stores(field.type) == pa.float64()
        else field
        for field in narrowed.schema
    ]
    return narrowed.cast(pa.schema(widened))


class RecordingRuntime:
    """The Polars runtime, recording the plans it is asked to compute."""

    name = "recording"

    def __init__(self) -> None:
        self.plans: list[Plan] = []
        self._polars = PolarsRuntime()

    def bind(
        self, dataset: Dataset, where: ir.Expr | None = None
    ) -> AbstractContextManager[Execution]:
        return self._recorded(self._polars.bind(dataset, where))

    @contextmanager
    def _recorded(
        self, binding: AbstractContextManager[Execution]
    ) -> Iterator[Execution]:
        with binding as execution:
            yield _Recording(execution, self.plans)


class _Recording:
    def __init__(self, execution: Execution, plans: list[Plan]) -> None:
        self._execution = execution
        self._plans = plans

    @property
    def snapshot(self) -> SnapshotInfo:
        return self._execution.snapshot

    @property
    def schema(self) -> pa.Schema:
        return self._execution.schema

    @property
    def invalid_values(self) -> Mapping[str, InvalidValues]:
        return self._execution.invalid_values

    def compute(self, plan: Plan) -> ComputeResult:
        self._plans.append(plan)
        return self._execution.compute(plan)
