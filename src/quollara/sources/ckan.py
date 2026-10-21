"""Resources on a CKAN open-data portal, read as snapshots."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote

import pyarrow as pa

from quollara.core.dataset import Snapshot
from quollara.core.errors import SourceError
from quollara.core.format import Format
from quollara.core.result import SnapshotInfo
from quollara.formats import Csv, Parquet
from quollara.formats._ckan import CkanDatastore
from quollara.sources._fetch import described, fetched, file_name, get
from quollara.sources._payload import read_file
from quollara.sources._reading import (
    FormatName,
    configured_format,
    format_named,
    reader,
    reading_options,
    validate_member,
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
        portal.resources("orders")                    # what the dataset offers
        orders = portal.resource("3f2a9c1e-…", name="orders")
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
        null_values: Sequence[str] | None = None,
        delimiter: str | None = None,
        encoding: str | None = None,
        member: str | None = None,
        format: FormatName | Format | None = None,
    ) -> CkanResource:
        """Describes one resource to check, without contacting the portal.

        Args:
            resource_id: The resource's ID, as in the URL of its page.
            name: Dataset name, used in results and reports. Defaults to the
                resource ID.
            schema: CSV shorthand: the type of each listed column, as a
                pyarrow type. Other columns are text. With the default
                datastore reader, overrides the portal's declared types.
                Cannot accompany a format object.
            null_values: Markers, besides an empty field, that mean a missing
                value. CSV shorthand; cannot accompany a format object.
            delimiter: CSV shorthand, defaulting to comma. The default
                datastore reader requires comma; an explicit CSV reader uses
                its own configuration. Cannot accompany a format object.
            encoding: CSV shorthand, defaulting to UTF-8. Decoding errors
                fail the snapshot. The default datastore reader requires
                UTF-8. Cannot accompany a format object.
            member: Exact ZIP member name for a file resource. Required when
                the archive has multiple files; otherwise its single file is
                selected automatically.
            format: A reusable format object, ``"csv"``, or ``"parquet"``.
                With no override, files use the portal's format or the
                member/URL extension, and datastore tables use CKAN metadata
                types with ``_id`` removed. An explicit CSV reader reads the
                same datastore dump using only its own options, preserving
                ``_id``; it never selects the original upload instead. A
                custom reader gets a file resource's bytes as they are, even
                when they are a ZIP file, unless the portal names the format
                ZIP, the URL ends in ``.zip``, or ``member=`` is given.

        Returns:
            The resource, read as a snapshot on each run.

        Raises:
            ValueError: If ``resource_id`` or ``name`` is empty, or
                ``delimiter`` is not one character, or an encoding, format,
                or member option is invalid.
            TypeError: If a ``schema`` value is not a pyarrow type, or
                ``null_values`` is a single string.
        """
        if not resource_id:
            raise ValueError("resource_id must be a non-empty string")
        chosen, csv = reading_options(format, schema, null_values, delimiter, encoding)
        validate_member(member)
        return CkanResource(
            self, resource_id, name=name, csv=csv, member=member, read_format=chosen
        )

    def __repr__(self) -> str:
        """Returns the portal's URL."""
        return f"Ckan({described(self._url)!r})"

    def _table_shape(self, resource_id: str) -> tuple[list[tuple[str, str]], int]:
        # The declared field types, and the exact row count, of a table.
        result = self._call(
            "datastore_search",
            f"datastore table {resource_id!r}",
            resource_id=resource_id,
            limit="0",
        )
        if result.get("total_was_estimated"):
            raise SourceError(
                f"the portal only estimated how many rows table {resource_id!r} "
                "has, so a snapshot of it cannot be verified"
            )
        fields = [(str(f["id"]), str(f.get("type", "text"))) for f in result["fields"]]
        return fields, int(result["total"])

    def _call(self, action: str, subject: str, **params: str) -> Any:
        url = f"{self._url}/api/3/action/{action}"
        response = get(url, params)
        try:
            body = response.json()
        except ValueError:
            body = None
        context = (
            f"{described(url)}: HTTP {response.status_code} while requesting {subject}"
        )
        if not response.is_success:
            detail = (
                _error_message(body["error"])
                if isinstance(body, dict) and body.get("error")
                else response.reason_phrase
            )
            guidance = (
                "; check the requested ID and API endpoint"
                if response.status_code == 404
                else ""
            )
            raise SourceError(f"{context}: {detail}{guidance}")
        if not isinstance(body, dict) or "success" not in body:
            raise SourceError(
                f"{context}: not a CKAN API "
                f"response; is {described(self._url)} a CKAN portal?"
            )
        if not body["success"]:
            raise SourceError(f"{context}: {_error_message(body.get('error'))}")
        return body["result"]


class CkanResource:
    """A resource on a CKAN portal, read as one snapshot per run.

    Each run first asks the portal what the resource is, so a resource that
    changes from a file to a table, or moves, is read as it is now.

    - **A file** is downloaded and parsed as by
      :class:`~quollara.sources.File`: CSV columns are text unless declared
      in ``schema``. The snapshot records the file's URL, its
      ``Last-Modified`` time, and the SHA-256 of its bytes.
    - **A datastore table** is downloaded in one request from the portal's
      dump, never from the resource's own URL, which may point to an old
      upload. The default reader applies the portal's types and drops
      ``_id``. A ``numeric`` column is read as ``float64`` only if no value
      would be rounded; otherwise the snapshot fails, naming the column, so
      declare its type in ``schema=``. An explicit reader uses its own
      interpretation. The table's
      row count is read before and after the dump, and must equal the
      number of rows in the parsed table. Otherwise the snapshot
      fails rather than mix two versions. The snapshot records the dump's
      URL and the SHA-256 of its bytes. CKAN
      does not record reliably when a table last changed, so that is left
      empty.

    CKAN offers no snapshot of a table, so a full replacement that keeps the
    same row count during a dump cannot be detected. For a true snapshot,
    read a file resource.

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
        member: str | None = None,
        read_format: str | Format | None = None,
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
        self._member = member
        self._read_format = read_format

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
            return self._table_snapshot()
        return self._file_snapshot(metadata)

    def __repr__(self) -> str:
        """Returns the resource's name and ID, and its format and kind if known."""
        known = {"format": self._format, "kind": self._kind}
        extra = "".join(f", {key}={value!r}" for key, value in known.items() if value)
        return f"CkanResource(name={self._name!r}, id={self._id!r}{extra})"

    def _table_snapshot(self) -> Snapshot:
        if self._member is not None:
            raise SourceError(
                "member applies to CKAN file resources only; the datastore "
                "dump is a CSV file, not a ZIP archive"
            )
        portal = self._portal
        fields, before = portal._table_shape(self._id)
        parser: Format
        if self._read_format is None:
            if self._csv.encoding != "utf-8" or self._csv.delimiter != ",":
                raise SourceError(
                    "the default CKAN datastore reader requires UTF-8 and comma; "
                    "choose an explicit Csv format to interpret the dump differently"
                )
            parser = CkanDatastore(
                fields, schema=self._csv.schema, null_values=self._csv.null_values
            )
        elif isinstance(self._read_format, str):
            parser = reader(format_named(self._read_format), self._csv)
        else:
            parser = self._read_format
        if isinstance(parser, Parquet):
            raise SourceError(
                "a CKAN datastore dump is CSV, so a Parquet reader cannot read it"
            )
        dump = f"{portal.url}/datastore/dump/{quote(self._id, safe='')}"
        with fetched(dump) as copy:
            _, after = portal._table_shape(self._id)
            parsed = parser.read(copy.path)
        received = parsed.table.num_rows
        if not before == after == received:
            raise SourceError(
                f"the table changed while it was read ({before} rows before, "
                f"{after} after, {received} received); "
                "the publisher may be updating it, so run again later"
            )
        info = SnapshotInfo(
            source=described(dump),
            taken_at=_utc_now(),
            sha256=copy.sha256,
            details=parsed.details,
        )
        return Snapshot(parsed.table, info)

    def _file_snapshot(self, metadata: Mapping[str, Any]) -> Snapshot:
        url = str(metadata.get("url") or "")
        if not url.lower().startswith(("http://", "https://")):
            raise SourceError(f"resource {self._id!r} has no URL to download")
        chosen = self._read_format
        named = str(metadata.get("format") or "")
        payload_name = file_name(url)
        if named.lower() == "zip":
            named = ""
            payload_name += ".zip"
        try:
            file_format = configured_format(
                payload_name,
                chosen if chosen is not None else named or None,
                self._csv,
                self._member,
            )
        except ValueError as exc:
            raise SourceError(f"resource {self._id!r}: {exc}") from exc
        with fetched(url) as copy:
            parsed = read_file(
                copy.path, payload_name, file_format, self._csv, self._member
            )
        info = SnapshotInfo(
            source=described(url),
            taken_at=_utc_now(),
            modified_at=copy.modified_at,
            sha256=copy.sha256,
            details=parsed.details,
        )
        return Snapshot(parsed.table, info)


def _error_message(error: object) -> str:
    if isinstance(error, dict) and error.get("message"):
        return str(error["message"])
    return str(error) if error else "the portal reported a failure"


def _utc_now() -> datetime:
    return datetime.now(UTC)
