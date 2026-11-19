"""Files in Google Cloud Storage, at ``gs://`` and ``gcs://``."""

from __future__ import annotations

from typing import ClassVar

import pyarrow.fs as pafs

from quollara.sources.stores._store import Store


class Gcs(Store):
    """Google Cloud Storage.

    The platform's Application Default Credentials are used: the
    environment's service account, or ``gcloud auth application-default
    login`` on a workstation.
    """

    schemes: ClassVar[tuple[str, ...]] = ("gs", "gcs")
    title: ClassVar[str] = "Google Cloud Storage"

    def reach(self, uri: str) -> tuple[pafs.FileSystem, str]:
        """Reaches the bucket with Application Default Credentials.

        Raises:
            OSError: If the store cannot be reached.
            ValueError: If Arrow does not take the URI.
        """
        filesystem, path = pafs.FileSystem.from_uri(uri)
        return filesystem, path
