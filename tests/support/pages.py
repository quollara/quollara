"""The services that pages of the user guide run against, by name.

A page that holds ``<!-- service: NAME -->`` runs with that service started
and its settings in the environment, so its code connects as a reader's
would, and its outputs are real. Each service holds the data its page
describes.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator

import pyarrow as pa
import pyarrow.parquet as pq

from support.s3 import KeyCheckingS3


@contextlib.contextmanager
def _s3() -> Iterator[dict[str, str]]:
    """Starts S3 with the landing bucket of the S3 page.

    Yields:
        The settings of the server: the ``AWS_*`` variables that Arrow's S3
        client reads, and the ``LANDING_*`` values that the page reads as a
        secret store would provide them.
    """
    server = KeyCheckingS3()
    try:
        holdings = pa.table(
            {
                "account_id": ["A-1", "A-2", None, "A-4"],
                "balance": [120.5, 80.0, 15.25, 300.0],
            }
        )
        server.filesystem.create_dir("landing")
        for path in (
            "landing/monthly/holdings_2026-11.parquet",
            "landing/daily/holdings/file_date=2026-11-12/part-0.parquet",
        ):
            with server.filesystem.open_output_stream(path) as out:
                pq.write_table(holdings, out)
        yield {
            "AWS_ENDPOINT_URL": server.endpoint,
            "AWS_ACCESS_KEY_ID": server.access_key,
            "AWS_SECRET_ACCESS_KEY": server.secret_key,
            "AWS_REGION": "us-east-1",
            "LANDING_ENDPOINT": server.endpoint,
            "LANDING_ACCESS_KEY": server.access_key,
            "LANDING_SECRET_KEY": server.secret_key,
        }
    finally:
        server.stop()


SERVICES: dict[str, Callable[[], contextlib.AbstractContextManager[dict[str, str]]]] = {
    "s3": _s3,
}
