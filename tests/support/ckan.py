"""A small CKAN portal on the local web server, for source tests.

It implements the four endpoints the CKAN source uses: ``package_show``,
``resource_show``, ``datastore_search`` (counts and field types), and
``/datastore/dump/{id}`` (CSV, sorted by ``_id``), over data tests control.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any
from urllib.parse import parse_qs, urlsplit

from support.web import LocalWebServer, Response


@dataclass
class FakeTable:
    """A datastore table: CKAN field types and rows, without ``_id``."""

    fields: list[tuple[str, str]]
    rows: list[tuple[Any, ...]] = field(default_factory=list)


class FakeCkanPortal:
    """Datasets, file resources, and datastore tables, served as CKAN does."""

    def __init__(self, web: LocalWebServer) -> None:
        self.web = web
        self.url = web.url("")
        self.datasets: dict[str, list[str]] = {}
        self.resources: dict[str, dict[str, Any]] = {}
        self.tables: dict[str, FakeTable] = {}
        self.during_dump: Callable[[], None] | None = None
        self.estimated_totals = False
        web.serve("/api/3/action/package_show", self._package_show)
        web.serve("/api/3/action/resource_show", self._resource_show)
        web.serve("/api/3/action/datastore_search", self._datastore_search)

    def add_file(
        self,
        dataset: str,
        resource_id: str,
        body: bytes,
        *,
        name: str,
        file_format: str,
        file_name: str = "data.csv",
        headers: Mapping[str, str] | None = None,
    ) -> str:
        """Adds a file resource and serves its body; returns the file's URL."""
        url = self.web.serve(
            f"/dataset/{dataset}/resource/{resource_id}/download/{file_name}",
            Response(body, headers=dict(headers or {})),
        )
        self._add(dataset, resource_id, name, file_format, url, datastore=False)
        return url

    def add_table(
        self,
        dataset: str,
        resource_id: str,
        *,
        name: str,
        fields: Sequence[tuple[str, str]],
        rows: Sequence[Sequence[Any]],
        stale_file: bytes = b"stale,upload\n1,2\n",
    ) -> None:
        """Adds a datastore table whose own URL points to an old upload."""
        stale_url = self.web.serve(
            f"/dataset/{dataset}/resource/{resource_id}/download/old-upload.csv",
            Response(stale_file),
        )
        self.tables[resource_id] = FakeTable(list(fields), [tuple(r) for r in rows])
        self._add(dataset, resource_id, name, "CSV", stale_url, datastore=True)
        self.web.serve(
            f"/datastore/dump/{resource_id}", lambda _: self._dump(resource_id)
        )

    def _add(
        self,
        dataset: str,
        resource_id: str,
        name: str,
        file_format: str,
        url: str,
        *,
        datastore: bool,
    ) -> None:
        self.datasets.setdefault(dataset, []).append(resource_id)
        self.resources[resource_id] = {
            "id": resource_id,
            "name": name,
            "format": file_format,
            "url": url,
            "datastore_active": datastore,
        }

    def _package_show(self, path: str) -> Response:
        dataset = _param(path, "id")
        if dataset not in self.datasets:
            return _not_found("Dataset")
        resources = [self.resources[rid] for rid in self.datasets[dataset]]
        return _success({"name": dataset, "resources": resources})

    def _resource_show(self, path: str) -> Response:
        resource = self.resources.get(_param(path, "id"))
        return _success(resource) if resource is not None else _not_found("Resource")

    def _datastore_search(self, path: str) -> Response:
        table = self.tables.get(_param(path, "resource_id"))
        if table is None:
            return _not_found("Resource")
        fields = [{"id": "_id", "type": "int"}]
        fields += [{"id": name, "type": kind} for name, kind in table.fields]
        return _success(
            {
                "fields": fields,
                "total": len(table.rows),
                "total_was_estimated": self.estimated_totals,
                "records": [],
                "limit": 0,
            }
        )

    def _dump(self, resource_id: str) -> Response:
        table = self.tables[resource_id]
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["_id", *(name for name, _ in table.fields)])
        for number, row in enumerate(table.rows, start=1):
            writer.writerow([number, *(_cell(value) for value in row)])
        if self.during_dump is not None:
            self.during_dump()
        return Response(buffer.getvalue().encode())


def _param(path: str, name: str) -> str:
    return parse_qs(urlsplit(path).query).get(name, [""])[0]


def _success(result: object) -> Response:
    body = {"success": True, "result": result}
    return Response(json.dumps(body).encode(), headers=_JSON)


def _not_found(what: str) -> Response:
    error = {
        "__type": "Not Found Error",
        "message": f"Not found: {what} was not found.",
    }
    body = {"success": False, "error": error}
    return Response(json.dumps(body).encode(), status=404, headers=_JSON)


def _cell(value: Any) -> str:
    match value:
        case None:
            return ""
        case datetime() | date() | time():
            return value.isoformat()
        case _:
            return str(value)


_JSON = {"Content-Type": "application/json"}


# A small table of licences, as a CKAN file and as a datastore table.
LICENCES_CSV = b"Licence No.,Ward\nB02-4741962,5\nB02-4728645,\n"
LICENCES_FIELDS = [("Licence No.", "text"), ("Ward", "int4")]
LICENCES_ROWS = [("B02-4741962", 5), ("B02-4728645", None)]
