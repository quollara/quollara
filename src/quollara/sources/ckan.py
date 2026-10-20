"""Resources on a CKAN open-data portal, read as snapshots."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

import pyarrow as pa

from quollara.core.dataset import Snapshot
from quollara.core.errors import SourceError
from quollara.core.result import SnapshotInfo
from quollara.sources._fetch import described, fetched, file_name, get
from quollara.sources._formats import (
    Csv,
    csv_options,
    format_named,
    format_of,
    reader,
    reject_compressed_name,
)

type ResourceKind = Literal["table", "file"]
"""How a portal holds a resource: as a datastore table, or as a file."""


class Ckan:
    """A CKAN open-data portal, whose resources can be checked.

    Creating a portal contacts nothing. :meth:`resources` lists what a
    dataset offers, and :meth:`resource` describes one resource to check, by
    its ID. Only CKAN's standard API is used.

    Example::

        portal = qa.sources.Ckan("https://ckan.example.org")
        portal.resources("business-licences")         # what the dataset offers
        licences = portal.resource("169e90ba-…", name="licences")
    """

    def __init__(self, url: str) -> None:
        """Describes a portal, without contacting it.

        Args:
            url: The portal's base URL, such as ``https://ckan.example.org``.

        Raises:
            ValueError: If ``url`` is not an http(s) URL.
        """
        if not url.lower().startswith(("http://", "https://")):
            raise ValueError(
                f"a CKAN portal's URL starts with http:// or https://, not {url!r}"
            )
        self._url = url.rstrip("/")

    @property
    def url(self) -> str:
        """The portal's base URL."""
        return self._url

    def resources(self, dataset: str) -> list[CkanResource]:
        """Lists a dataset's resources, each ready to check.

        This contacts the portal. To declare a file's column types, pass its
        ID to :meth:`resource` with ``schema=``.

        Args:
            dataset: The dataset's name or ID, as in the URL of its page.

        Returns:
            The dataset's resources, in the portal's order, named as on the
            portal, with their format and kind.

        Raises:
            SourceError: If the portal cannot be reached, or has no such
                dataset.
        """
        package = self._call("package_show", f"dataset {dataset!r}", id=dataset)
        return [CkanResource._listed(self, item) for item in package["resources"]]

    def resource(
        self,
        resource_id: str,
        *,
        name: str | None = None,
        schema: Mapping[str, pa.DataType] | None = None,
        null_values: Sequence[str] = (),
        delimiter: str = ",",
    ) -> CkanResource:
        """Describes one resource to check, without contacting the portal.

        Args:
            resource_id: The resource's ID, as in the URL of its page.
            name: Dataset name, used in results and reports. Defaults to the
                resource ID.
            schema: For a CSV file: the type of each listed column, as a
                pyarrow type. Other columns are text. For a datastore table,
                types that replace those the portal declares.
            null_values: Markers, besides an empty field, that mean a missing
                value.
            delimiter: For a CSV file: the character between fields.

        Returns:
            The resource, read as a snapshot on each run.

        Raises:
            ValueError: If ``resource_id`` or ``name`` is empty, or
                ``delimiter`` is not one character.
            TypeError: If a ``schema`` value is not a pyarrow type, or
                ``null_values`` is a single string.
        """
        if not resource_id:
            raise ValueError("resource_id must be a non-empty string")
        csv = csv_options(schema, null_values, delimiter)
        return CkanResource(self, resource_id, name=name, csv=csv)

    def __repr__(self) -> str:
        """Returns the portal's URL."""
        return f"Ckan({described(self._url)!r})"

    def _call(self, action: str, subject: str, **params: str) -> Any:
        url = f"{self._url}/api/3/action/{action}"
        response = get(url, params)
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or "success" not in body:
            raise SourceError(
                f"{described(url)}: HTTP {response.status_code}: not a CKAN API "
                f"response; is {described(self._url)} a CKAN portal?"
            )
        if response.status_code == 404:
            raise SourceError(f"{described(self._url)} has no {subject}")
        if not body["success"]:
            raise SourceError(
                f"{described(url)}: HTTP {response.status_code}: "
                f"{_error_message(body.get('error'))}"
            )
        return body["result"]


class CkanResource:
    """A resource on a CKAN portal, read as one snapshot per run.

    Each run first asks the portal what the resource is, so a resource that
    changes from a file to a table, or moves, is read as it is now. A file
    is downloaded and parsed as by :class:`~quollara.sources.File`: CSV
    columns are text unless declared in ``schema``, and the snapshot records
    the file's URL, its ``Last-Modified`` time, and the SHA-256 of its bytes.

    Create one with :meth:`Ckan.resource` or :meth:`Ckan.resources`.
    """

    def __init__(
        self,
        portal: Ckan,
        resource_id: str,
        *,
        name: str | None = None,
        csv: Csv | None = None,
        file_format: str | None = None,
        kind: ResourceKind | None = None,
    ) -> None:
        """Describes a resource; use :meth:`Ckan.resource` instead.

        Raises:
            ValueError: If ``name`` is empty.
        """
        self._portal = portal
        self._id = resource_id
        self._name = name if name is not None else resource_id
        if not self._name:
            raise ValueError("dataset name must be a non-empty string")
        self._csv = csv if csv is not None else Csv()
        self._format = file_format
        self._kind: ResourceKind | None = kind

    @classmethod
    def _listed(cls, portal: Ckan, metadata: Mapping[str, Any]) -> CkanResource:
        resource_id = str(metadata["id"])
        return cls(
            portal,
            resource_id,
            name=str(metadata.get("name") or resource_id),
            file_format=str(metadata.get("format") or "") or None,
            kind="table" if metadata.get("datastore_active") else "file",
        )

    @property
    def id(self) -> str:
        """The resource's ID on the portal."""
        return self._id

    @property
    def name(self) -> str:
        """Dataset name, used in results and reports."""
        return self._name

    @property
    def format(self) -> str | None:
        """The format the portal gave when the resource was listed, if listed."""
        return self._format

    @property
    def kind(self) -> ResourceKind | None:
        """``"table"`` or ``"file"`` as the portal said when listed, if listed."""
        return self._kind

    def snapshot(self) -> Snapshot:
        """Asks the portal what the resource is, then reads all of it.

        Returns:
            The resource's data, with where it came from and when.

        Raises:
            SourceError: If the portal cannot be reached, has no such
                resource, or the resource cannot be read completely.
        """
        metadata = self._portal._call(
            "resource_show", f"resource {self._id!r}", id=self._id
        )
        if metadata.get("datastore_active"):
            raise SourceError(
                f"resource {self._id!r} is a datastore table, which cannot be read yet"
            )
        return self._file_snapshot(metadata)

    def __repr__(self) -> str:
        """Returns the resource's name and ID, and its format and kind if known."""
        known = {"format": self._format, "kind": self._kind}
        extra = "".join(f", {key}={value!r}" for key, value in known.items() if value)
        return f"CkanResource(name={self._name!r}, id={self._id!r}{extra})"

    def _file_snapshot(self, metadata: Mapping[str, Any]) -> Snapshot:
        url = str(metadata.get("url") or "")
        if not url.lower().startswith(("http://", "https://")):
            raise SourceError(f"resource {self._id!r} has no URL to download")
        named = str(metadata.get("format") or "")
        try:
            reject_compressed_name(file_name(url))
            file_format = format_named(named) if named else format_of(file_name(url))
            parser = reader(file_format, self._csv)
        except ValueError as exc:
            raise SourceError(f"resource {self._id!r}: {exc}") from exc
        with fetched(url) as copy:
            table = parser.read(copy.path)
        info = SnapshotInfo(
            source=described(url),
            taken_at=_utc_now(),
            modified_at=copy.modified_at,
            sha256=copy.sha256,
        )
        return Snapshot(table, info)


def _error_message(error: object) -> str:
    if isinstance(error, dict) and error.get("message"):
        return str(error["message"])
    return str(error) if error else "the portal reported a failure"


def _utc_now() -> datetime:
    return datetime.now(UTC)
