"""Failing rows that hold a column of each kind a Parquet file treats apart."""

import pyarrow as pa

from quollara.core.export import FailingRows

MIXED = FailingRows(
    rows=pa.table(
        {
            # Parquet holds text as it is.
            "licence": pa.array([None, None], pa.string()),
            # Parquet holds run-end encoded values only decoded.
            "region": pa.RunEndEncodedArray.from_arrays(
                pa.array([1, 2], pa.int32()),
                pa.array(["East", "West"]),
                type=pa.run_end_encoded(pa.int32(), pa.string()),
            ),
            # Parquet holds no interval at all.
            "renewal": pa.array([(6, 0, 0), (12, 0, 0)], pa.month_day_nano_interval()),
        }
    ),
    indices={"not_null:licence": pa.array([0, 1])},
)
"""Two failing rows: text, run-end encoded text, and an interval."""

LEFT_OUT = {"renewal": "Parquet cannot hold month_day_nano_interval"}
"""What a Parquet destination leaves out of :data:`MIXED`."""
