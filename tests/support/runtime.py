"""Runtimes for tests, and computing a plan through a runtime's binding."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager

import pyarrow as pa

from quollara.core.dataset import Dataset
from quollara.core.result import SnapshotInfo
from quollara.core.runtime import ComputeResult, Execution, Plan, Runtime
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources import InMemory


def compute(runtime: Runtime, data: pa.Table | Dataset, plan: Plan) -> ComputeResult:
    """Binds the data, reads it, and computes the plan on it.

    The result is returned after the binding ends. The runtimes under test
    keep their failing rows in memory, so they stay readable afterwards.

    Args:
        runtime: The runtime under test.
        data: A dataset, or a table to check as an in-memory dataset.
        plan: What to compute.
    """
    dataset = InMemory(data) if isinstance(data, pa.Table) else data
    with runtime.bind(dataset) as execution:
        return execution.compute(plan)


class RecordingRuntime:
    """The Polars runtime, recording the plans it is asked to compute."""

    name = "recording"

    def __init__(self) -> None:
        self.plans: list[Plan] = []
        self._polars = PolarsRuntime()

    def bind(self, dataset: Dataset) -> AbstractContextManager[Execution]:
        return self._recorded(self._polars.bind(dataset))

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

    def compute(self, plan: Plan) -> ComputeResult:
        self._plans.append(plan)
        return self._execution.compute(plan)
