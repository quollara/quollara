"""Where files are kept: one adapter per store, chosen by a URI's scheme.

``File`` and ``Folder`` read a location such as ``s3://bucket/key`` through
the store that serves its scheme. Each store reaches its files with the
platform's own credentials; Quollara takes no keys of its own and records
none. A new store is a subclass of :class:`Store`.
"""

from quollara.sources.stores._store import Store, StoreFailure
from quollara.sources.stores.gcs import Gcs
from quollara.sources.stores.s3 import S3
from quollara.sources.stores.sftp import Sftp, sftp_filesystem

__all__ = ["S3", "Gcs", "Sftp", "Store", "StoreFailure", "sftp_filesystem"]
