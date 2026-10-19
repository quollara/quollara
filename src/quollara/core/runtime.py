"""The execution contract between the runner and runtimes."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from quollara.core import ir
from quollara.core.dataset import Dataset


@dataclass(frozen=True, slots=True)
class Plan:
    """The metrics to compute against one dataset.

    Attributes:
        metrics: Aggregations to compute, by key. Keys are opaque to runtimes;
            the runner namespaces them per check.
    """

    metrics: Mapping[str, ir.Agg]


@dataclass(frozen=True, slots=True)
class ComputeResult:
    """What a runtime computed for a plan.

    Every key in the plan appears in exactly one of ``values`` or ``errors``.

    Attributes:
        row_count: The total number of rows in the dataset.
        values: Computed metric values by key, as plain Python scalars
            (``int``, ``float``, ``str``, ``bool``, or ``None``), never
            engine-specific types.
        errors: Messages for metrics that could not be computed, by key.
    """

    row_count: int
    values: Mapping[str, Any] = field(default_factory=dict)
    errors: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Rejects keys that were both computed and failed.

        Raises:
            ValueError: If a key appears in both ``values`` and ``errors``.
        """
        overlap = self.values.keys() & self.errors.keys()
        if overlap:
            raise ValueError(
                f"metric keys in both values and errors: {sorted(overlap)}"
            )


class Runtime(Protocol):
    """An execution engine that computes metrics against a dataset."""

    @property
    def name(self) -> str:
        """Runtime name, recorded in run results."""
        ...

    def supports(self, node_type: type[ir.Node]) -> bool:
        """Reports whether this runtime can execute a kind of IR node.

        The runner checks every node in a check's metrics before running it,
        so an unsupported rule fails with a clear error before data is read.

        Args:
            node_type: The IR node class to check.

        Returns:
            True if the runtime can translate nodes of this type.
        """
        ...

    def compute(self, dataset: Dataset, plan: Plan) -> ComputeResult:
        """Computes every metric in the plan, ideally in a single pass.

        Every metric must first be type-checked against the dataset's Arrow
        schema with :func:`quollara.core.typecheck.check`. A metric that fails,
        or that cannot be computed for another reason, is reported in
        ``ComputeResult.errors`` and does not affect the other metrics. Type
        errors are reported with the checker's message, so they are identical
        on every runtime.

        Args:
            dataset: The dataset to read.
            plan: The metrics to compute.

        Returns:
            The row count, plus a value or an error for every metric key.

        Raises:
            SourceError: If the dataset cannot be read.
            ExecutionError: If the runtime fails as a whole.
        """
        ...
