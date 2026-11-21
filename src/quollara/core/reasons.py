"""Reason codes: why a delivery step failed, from one catalogue.

A record says why a step failed twice: as a code from this catalogue, for
programs and analysis, and as a message, for people. Messages can be
reworded; codes keep their meaning, so failures can be counted and grouped
over time without reading text.

A code is written ``<subject>_<state>`` in lowercase ``snake_case``, such as
``file_missing``. It names what was found, never the step (which has its own
field), an engine, or a value from the data. The specifics go in the step's
``details``, under the keys listed here. One code means the same from every
adapter: the record says which adapter looked.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

__all__ = [
    "CATALOGUE",
    "MISMATCHES",
    "STEPS",
    "STOPPED_BY",
    "Mismatch",
    "Reason",
    "check_code",
    "reason",
]

type DeliveryStepName = Literal["availability", "readable", "expected_schema", "rows"]

STEPS: tuple[DeliveryStepName, ...] = (
    "availability",
    "readable",
    "expected_schema",
    "rows",
)
"""A delivery's steps, in the order they are decided."""

type StoppedBy = Literal["availability", "readable", "expected_schema", "rows", "run"]

STOPPED_BY: tuple[StoppedBy, ...] = (*STEPS, "run")
"""What stopped a step or a check that did not run: the delivery step that
failed, or ``"run"`` when the run stopped before it, such as on an error."""


@dataclass(frozen=True, slots=True)
class Reason:
    """One reason code.

    Attributes:
        step: The delivery step the code belongs to.
        code: The code, such as ``"file_missing"``.
        meaning: What it means, in words.
        details: The keys its ``details`` can hold, such as ``("rows",)``.
    """

    step: DeliveryStepName
    code: str
    meaning: str
    details: tuple[str, ...] = ()


CATALOGUE: tuple[Reason, ...] = (
    Reason("availability", "file_missing", "no file at the place"),
    Reason(
        "availability", "path_not_file", "something is at the place, but not a file"
    ),
    Reason(
        "availability",
        "file_too_old",
        "the file was last written before the time given",
        ("modified_at", "since"),
    ),
    Reason("availability", "folder_missing", "no folder at the place"),
    Reason("availability", "folder_empty", "the folder holds no files"),
    Reason(
        "availability", "files_missing", "no file in the folder is for these values"
    ),
    Reason("availability", "table_missing", "no table or view by that name"),
    Reason("availability", "rows_missing", "the table has no rows with these values"),
    Reason("readable", "csv_header_missing", "the CSV has no header row"),
    Reason(
        "readable",
        "csv_encoding_invalid",
        "the CSV's text is not valid in its encoding",
        ("encoding",),
    ),
    Reason(
        "readable",
        "csv_rows_uneven",
        "rows of the CSV do not have the header's number of fields",
        ("rows", "first_row", "fields", "expected_fields"),
    ),
    Reason("readable", "parquet_invalid", "the file is not valid Parquet"),
    Reason("readable", "zip_invalid", "the file is not a valid ZIP archive"),
    Reason(
        "readable", "zip_member_missing", "the ZIP archive does not hold the member"
    ),
    Reason(
        "readable",
        "zip_member_ambiguous",
        "the ZIP archive holds several files, and the member names none of them alone",
        ("members",),
    ),
    Reason("readable", "zip_member_corrupt", "the ZIP member's bytes are damaged"),
    Reason(
        "readable",
        "zip_member_incomplete",
        "the ZIP member is shorter than its stated size",
        ("expected_bytes", "received_bytes"),
    ),
    Reason(
        "readable",
        "files_columns_differ",
        "the delivery's files do not have the same columns",
        ("file", "first_file"),
    ),
    Reason(
        "readable",
        "layout_column_in_file",
        "a file has a column that the folder's layout also names",
        ("file", "column"),
    ),
    Reason(
        "readable",
        "data_invalid",
        "the data could not be read, for a reason the reader did not name",
    ),
    Reason("expected_schema", "columns_differ", "the columns are not as expected"),
    Reason("rows", "rows_too_few", "fewer rows than expected", ("rows", "min_rows")),
)
"""Every reason code Quollara gives, by step."""


type MismatchKind = Literal[
    "column_missing",
    "column_extra",
    "column_type_differs",
    "column_values_invalid",
    "columns_out_of_order",
]


@dataclass(frozen=True, slots=True)
class Mismatch:
    """One kind of difference between the expected columns and the source's.

    Attributes:
        kind: The kind, such as ``"column_missing"``.
        meaning: What it means, in words.
    """

    kind: MismatchKind
    meaning: str


MISMATCHES: tuple[Mismatch, ...] = (
    Mismatch("column_missing", "an expected column is not in the source"),
    Mismatch("column_extra", "the source has a column that is not expected"),
    Mismatch("column_type_differs", "a column's type is not the expected one"),
    Mismatch(
        "column_values_invalid",
        "values of a column read from text are not of its expected type",
    ),
    Mismatch("columns_out_of_order", "the columns are not in the expected order"),
)
"""Every kind of schema mismatch, in the order a delivery lists them."""

_BY_CODE = {entry.code: entry for entry in CATALOGUE}
_FORM = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)+")


def reason(code: str) -> Reason:
    """Returns a code's entry in the catalogue.

    Raises:
        KeyError: If the catalogue has no such code.
    """
    return _BY_CODE[code]


def check_code(code: object) -> str:
    """Returns a reason code, if it is written as one.

    Adapters outside Quollara may give codes of their own, so the form is
    checked, not the catalogue.

    Raises:
        TypeError: If the code is not text.
        ValueError: If it is not ``<subject>_<state>`` in lowercase
            ``snake_case``.
    """
    if not isinstance(code, str):
        raise TypeError(f"a reason code is text, got {type(code).__name__}")
    if not _FORM.fullmatch(code):
        raise ValueError(
            f"a reason code is <subject>_<state> in lowercase snake_case, not {code!r}"
        )
    return code
