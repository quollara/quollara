"""Resources on a CKAN open-data portal, read as snapshots."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote

import pyarrow as pa

from quollara.core.dataset import Snapshot
from quollara.core.errors import ErrorType, SourceError
from quollara.core.format import Format
from quollara.core.result import (
    Consistency,
    FingerprintCovers,
    FingerprintKind,
    SourceFile,
    SourceInfo,
    SourceKind,
)
from quollara.formats import Parquet
from quollara.sources._fetch import described, fetched, file_name, get, http_error
from quollara.sources._payload import read_file
from quollara.sources._reading import FormatName, Reading, ReadingError
from quollara.sources.ckan._datastore import CkanDatastore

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
            name: The dataset's name in results and reports; the resource ID
                by default.
            schema: The types of some columns, such as
                ``{"amount": pa.float64()}``. Other columns of a file are
                text; for a datastore table, these replace the portal's
                types.
            null_values: Text that means a missing value, besides an empty
                field, such as ``["NA"]``.
            delimiter: The character between CSV fields; a comma by default.
                A datastore table needs a comma, unless ``format`` is given.
            encoding: The text encoding; UTF-8 by default. A datastore table
                needs UTF-8, unless ``format`` is given.
            member: For a file resource that is a ZIP archive, the member to
                read; required when it holds more than one file.
            format: ``"csv"``, ``"parquet"``, or a format reader, which then
                holds every CSV setting, instead of ``schema=`` and the rest.
                By default, a file uses the portal's format or its extension,
                and a datastore table the portal's types. A CSV reader reads
                a datastore table's dump with its own settings, keeping
                ``_id``. A custom reader gets a file's bytes as they are, as
                with :class:`~quollara.sources.File`.

        Returns:
            The resource, read as a snapshot on each run.

        Raises:
            ValueError: If ``resource_id`` or ``name`` is empty, or a format,
                CSV, or member option is invalid.
            TypeError: If a ``schema`` value is not a pyarrow type, or
                ``null_values`` is a single string.
        """
        if not resource_id:
            raise ValueError("resource_id must be a non-empty string")
        reading = Reading.of(
            format,
            schema=schema,
            null_values=null_values,
            delimiter=delimiter,
            encoding=encoding,
            member=member,
        )
        return CkanResource(self, resource_id, name=name, reading=reading)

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
                "has, so a snapshot of it cannot be verified",
                error_type=ErrorType.NOT_SUPPORTED,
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
            # CKAN's message is about the request, not the data, so it stays.
            raise http_error(
                f"{context}: {detail}",
                response.status_code,
                engine_code=_error_code(body),
                helps="Check the requested ID and API endpoint."
                if response.status_code == 404
                else None,
            )
        if not isinstance(body, dict) or "success" not in body:
            raise SourceError(
                f"{context}: not a CKAN API "
                f"response; is {described(self._url)} a CKAN portal?",
                error_type=ErrorType.NOT_FOUND,
            )
        if not body["success"]:
            raise SourceError(
                f"{context}: {_error_message(body.get('error'))}",
                engine_code=_error_code(body),
            )
        return body["result"]


class CkanResource:
    """A resource on a CKAN portal, read as one snapshot per run.

    Each run first asks the portal what the resource is now, then reads it:

    - **A file** is downloaded and read as :class:`~quollara.sources.File`
      reads one. The run records its URL, last-modified time, and SHA-256.
    - **A datastore table** is downloaded whole from the portal's dump, with
      the portal's column types, without CKAN's ``_id`` column. A
      ``numeric`` column is read as ``float64`` only if no value changes;
      otherwise it is read as text, and only the checks that use it error,
      naming the column to declare in ``schema=``.
      The table's row count, read before and after the download, must match
      the rows read. The run records the dump's URL and SHA-256.

    CKAN cannot hold a table still while it is read, so a replacement that
    keeps the same row count goes unnoticed; a file resource has no such
    gap.

    Create one with :meth:`Ckan.resource` or :meth:`Ckan.resources`.
    """

    def __init__(
        self,
        portal: Ckan,
        resource_id: str,
        *,
        name: str | None = None,
        reading: Reading | None = None,
        listed_format: str | None = None,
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
        self._reading = reading if reading is not None else Reading()
        self._listed_format = listed_format
        self._kind: ResourceKind | None = kind

    @classmethod
    def _listed(cls, portal: Ckan, metadata: Mapping[str, Any]) -> CkanResource:
        resource_id = str(metadata["id"])
        return cls(
            portal,
            resource_id,
            name=str(metadata.get("name") or resource_id),
            listed_format=str(metadata.get("format") or "") or None,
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
        return self._listed_format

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
        known = {"format": self._listed_format, "kind": self._kind}
        extra = "".join(f", {key}={value!r}" for key, value in known.items() if value)
        return f"CkanResource(name={self._name!r}, id={self._id!r}{extra})"

    def _table_snapshot(self) -> Snapshot:
        if self._reading.member is not None:
            raise SourceError(
                "member applies to CKAN file resources only; the datastore "
                "dump is a CSV file, not a ZIP archive",
                error_type=ErrorType.INVALID_DEFINITION,
            )
        portal = self._portal
        fields, before = portal._table_shape(self._id)
        parser = self._reading.chosen_reader()
        if parser is None:
            csv = self._reading.csv
            if csv.encoding != "utf-8" or csv.delimiter != ",":
                raise SourceError(
                    "the default CKAN datastore reader requires UTF-8 and comma",
                    error_type=ErrorType.INVALID_DEFINITION,
                    helps="Choose an explicit Csv format to read the dump differently.",
                )
            parser = CkanDatastore(
                fields, schema=csv.schema, null_values=csv.null_values
            )
        if isinstance(parser, Parquet):
            raise SourceError(
                "a CKAN datastore dump is CSV, so a Parquet reader cannot read it",
                error_type=ErrorType.INVALID_DEFINITION,
            )
        dump = f"{portal.url}/datastore/dump/{quote(self._id, safe='')}"
        with fetched(dump) as copy:
            _, after = portal._table_shape(self._id)
            parsed = parser.read(copy.path)
        received = parsed.table.num_rows
        if not before == after == received:
            raise SourceError(
                f"the table changed while it was read ({before} rows before, "
                f"{after} after, {received} received); the publisher may be "
                "updating it",
                error_type=ErrorType.UNAVAILABLE,
                helps="Run again later.",
            )
        info = SourceInfo(
            name=described(dump),
            kind=SourceKind.TABLE,
            taken_at=_utc_now(),
            data_as_of=copy.copied_at,
            fingerprint_kind=FingerprintKind.SHA256,
            fingerprint=copy.sha256,
            fingerprint_covers=FingerprintCovers.FILE,
            consistency=Consistency.ROW_COUNT_CHECKED,
            details=parsed.details,
        )
        return Snapshot(parsed.table, info, parsed.declared)

    def _file_snapshot(self, metadata: Mapping[str, Any]) -> Snapshot:
        url = str(metadata.get("url") or "")
        if not url.lower().startswith(("http://", "https://")):
            raise SourceError(
                f"resource {self._id!r} has no URL to download",
                error_type=ErrorType.NOT_FOUND,
            )
        listed = str(metadata.get("format") or "")
        payload_name = file_name(url)
        if listed.lower() == "zip":
            listed = ""
            payload_name += ".zip"
        try:
            reading = self._reading.with_listed_format(listed or None)
            reading.known_reader(payload_name)
        except ReadingError as exc:
            raise exc.source_error(f"resource {self._id!r}") from exc
        with fetched(url) as copy:
            parsed = read_file(copy.path, payload_name, reading)
        shown = described(url)
        info = SourceInfo(
            name=shown,
            kind=SourceKind.FILE,
            taken_at=_utc_now(),
            data_as_of=copy.copied_at,
            modified_at=copy.modified_at,
            fingerprint_kind=FingerprintKind.SHA256,
            fingerprint=copy.sha256,
            fingerprint_covers=FingerprintCovers.FILE,
            consistency=Consistency.COPY,
            details=parsed.details,
            files=(SourceFile(shown, copy.size, copy.modified_at, copy.sha256),),
        )
        return Snapshot(parsed.table, info, parsed.declared)


def _error_code(body: object) -> str | None:
    # CKAN names each error's kind, such as "Not Found Error".
    error = body.get("error") if isinstance(body, dict) else None
    kind = error.get("__type") if isinstance(error, dict) else None
    return str(kind) if kind else None


def _error_message(error: object) -> str:
    if isinstance(error, dict) and error.get("message"):
        return str(error["message"])
    return str(error) if error else "the portal reported a failure"


def _utc_now() -> datetime:
    return datetime.now(UTC)
