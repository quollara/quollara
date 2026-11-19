"""The store adapter: where files are kept, reached by a URI's scheme."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar
from urllib.parse import unquote, urlsplit

import pyarrow.fs as pafs

from quollara.core.errors import ErrorType


class Store(ABC):
    """A place that keeps files, such as S3, reached by a URI's scheme.

    ``File`` and ``Folder`` read a location whose scheme a store serves
    through that store, as a ``pyarrow.fs.FileSystem``: looking, listing and
    copying are then the same for every store. A store is added by
    subclassing; it serves its schemes once its module is imported. A store
    only reads.

    Attributes:
        schemes: The URI schemes it serves, lowercase, such as ``("s3",)``.
        title: Its name in messages, such as ``"S3"``.
    """

    schemes: ClassVar[tuple[str, ...]] = ()
    title: ClassVar[str] = ""
    _serving: ClassVar[dict[str, type[Store]]] = {}

    def __init_subclass__(cls, **kwargs: object) -> None:
        """Serves the subclass's schemes.

        Raises:
            TypeError: If it names no scheme, or a scheme another store
                serves.
        """
        super().__init_subclass__(**kwargs)
        if not cls.schemes or not cls.title:
            raise TypeError(f"{cls.__name__} must name its schemes and title")
        for scheme in cls.schemes:
            serving = Store._serving.get(scheme)
            if serving is not None and serving.__qualname__ != cls.__qualname__:
                raise TypeError(f"{scheme}:// is served by {serving.__name__}")
            Store._serving[scheme] = cls

    @staticmethod
    def serving(scheme: str) -> Store | None:
        """Returns the store that serves a scheme, or None if none does."""
        store = Store._serving.get(scheme.lower())
        return None if store is None else store()

    @staticmethod
    def known() -> tuple[str, ...]:
        """Every scheme a store serves, in order, as ``s3://``."""
        return tuple(f"{scheme}://" for scheme in sorted(Store._serving))

    def check(self, uri: str) -> None:
        """Checks a location's URI without connecting.

        By default a URI names a bucket and a path in it, as
        ``s3://bucket/key``.

        Raises:
            ValueError: If the URI cannot name a file or folder here.
        """
        parts = urlsplit(uri)
        if not parts.netloc or parts.path in ("", "/"):
            scheme = parts.scheme.lower()
            raise ValueError(
                f"{scheme}:// needs a bucket and a path, as {scheme}://bucket/key"
            )

    def path(self, uri: str) -> str:
        """Returns where a URI points inside this store's filesystem.

        By default the bucket and the key, as ``bucket/key``, as Arrow's
        filesystems name them.
        """
        parts = urlsplit(uri)
        return f"{parts.netloc}{unquote(parts.path)}"

    @abstractmethod
    def reach(self, uri: str) -> tuple[pafs.FileSystem, str]:
        """Returns a filesystem reached with the platform's credentials.

        It may connect, as to find a bucket's region or to log in.

        Args:
            uri: A URI this store serves, already checked.

        Returns:
            The filesystem, and where the URI points inside it.

        Raises:
            OSError: If the store cannot be reached; a :class:`StoreFailure`
                when the store knows why.
            ValueError: If the URI is not one the platform's filesystem takes.
        """


class StoreFailure(OSError):
    """A store's failure that the store understands, in its own words.

    Its message names no data, so the run says it as it is.

    Attributes:
        error_type: What kind of failure it is.
        helps: What helps, as a sentence, or None.
    """

    def __init__(
        self, message: str, error_type: ErrorType, helps: str | None = None
    ) -> None:
        """Keeps the message, its type, and what helps."""
        super().__init__(message)
        self.error_type = error_type
        self.helps = helps
