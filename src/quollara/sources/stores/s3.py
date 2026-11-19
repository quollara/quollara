"""Files in S3 and S3-compatible stores, at ``s3://`` and ``s3a://``."""

from __future__ import annotations

from typing import ClassVar

import pyarrow.fs as pafs

from quollara.sources.stores._store import Store


class S3(Store):
    """Amazon S3, and stores that speak its protocol.

    ``s3a://`` is Hadoop's name for the same bucket and key, as Spark
    configurations write it; it is read as ``s3://``. The platform's AWS
    credential chain is used: environment variables, shared configuration
    and credential files, and the instance's role. ``AWS_ENDPOINT_URL``
    points it at an S3-compatible store.
    """

    schemes: ClassVar[tuple[str, ...]] = ("s3", "s3a")
    title: ClassVar[str] = "S3"

    def reach(self, uri: str) -> tuple[pafs.FileSystem, str]:
        """Reaches the bucket with the AWS credential chain.

        Raises:
            OSError: If the store cannot be reached.
            ValueError: If Arrow does not take the URI.
        """
        scheme, rest = uri.split("://", 1)
        if scheme.lower() == "s3a":
            uri = f"s3://{rest}"
        filesystem, path = pafs.FileSystem.from_uri(uri)
        return filesystem, path
