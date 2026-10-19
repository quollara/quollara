"""The dataset contract between sources and runtimes."""

from typing import Protocol

import pyarrow as pa


class Dataset(Protocol):
    """A tabular dataset that can be read as a stream of Arrow record batches.

    Sources implement this protocol and runtimes consume it, so the two never
    depend on each other.
    """

    @property
    def name(self) -> str:
        """Human-readable dataset name, used in results and reports."""
        ...

    def read(self) -> pa.RecordBatchReader:
        """Streams the dataset as Arrow record batches.

        Each call returns a new reader positioned at the start of the data, so
        a dataset can be read more than once. The schema is available from the
        reader before any batch is consumed.

        Returns:
            A reader over the dataset's record batches.

        Raises:
            SourceError: If the data cannot be read.
        """
        ...
