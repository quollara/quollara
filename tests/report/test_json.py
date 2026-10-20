import json
import math
from datetime import date, timedelta
from decimal import Decimal

import quollara as qa
from quollara.core.result import SnapshotInfo

from .results import STARTED, check, errored, run_result


def reject(constant: str) -> object:
    raise AssertionError(f"{constant} is not valid in strict JSON")


def test_document_is_the_result_dictionary() -> None:
    result = run_result(
        check("custom:nan", observed=math.nan, expected=math.inf),
        check("custom:decimal", observed=Decimal("12.50"), expected=date(2026, 1, 1)),
        check("custom:duration", observed=timedelta(minutes=90), expected=None),
        errored(),
        exported_to="memory",
        snapshot=SnapshotInfo(
            source="https://example.org/orders.csv", taken_at=STARTED
        ),
    )

    document = json.loads(qa.report.to_json(result), parse_constant=reject)

    assert document == result.to_dict()
    assert next(iter(document)) == "schema_version"


def test_text_outside_ascii_is_kept() -> None:
    result = run_result(check(description="durée de livraison ≤ 5 jours"))

    assert "durée de livraison ≤ 5 jours" in qa.report.to_json(result)


def test_document_is_indented_by_default() -> None:
    assert qa.report.to_json(run_result()).startswith('{\n  "schema_version": 1,\n')


def test_no_indent_gives_a_single_line() -> None:
    text = qa.report.to_json(run_result(check(), errored()), indent=None)

    assert "\n" not in text
    assert text.startswith('{"schema_version": 1, ')
