import json
import math
from datetime import date, timedelta
from decimal import Decimal

import pytest
from support.records import document

import quollara as qa
from quollara.core.result import Requirement, SnapshotInfo

from .results import STARTED, check, errored, run_result


def reject(constant: str) -> object:
    raise AssertionError(f"{constant} is not valid in strict JSON")


class TestToJson:
    def test_a_saved_document_retains_all_its_values(self) -> None:
        saved = document()
        assert json.loads(qa.report.to_json(saved)) == saved

    def test_invalid_saved_values_are_rejected_without_quoting_them(self) -> None:
        saved = document()
        saved["checks"][0]["observed"] = "PRIVATE_VALUE"
        with pytest.raises(ValueError, match="checks/0/observed") as caught:
            qa.report.to_json(saved)
        assert "PRIVATE_VALUE" not in str(caught.value)

    def test_document_is_the_result_dictionary(self) -> None:
        result = run_result(
            check("custom:nan", observed=math.nan, unit=None, required=None),
            check(
                "custom:decimal",
                observed=Decimal("12.50"),
                unit=None,
                required=Requirement(Decimal("10"), math.inf),
            ),
            check(
                "custom:date",
                observed=date(2026, 1, 1),
                unit=None,
                required=Requirement(minimum=date(2025, 12, 31)),
            ),
            check("custom:duration", observed=timedelta(minutes=90), unit=None),
            errored(),
            snapshot=SnapshotInfo(
                source="https://example.org/orders.csv", taken_at=STARTED
            ),
        )

        document = json.loads(qa.report.to_json(result), parse_constant=reject)

        assert document == result.to_dict()
        assert next(iter(document)) == "schema_version"

    def test_text_outside_ascii_is_kept(self) -> None:
        result = run_result(check(description="durée de livraison ≤ 5 jours"))

        assert "durée de livraison ≤ 5 jours" in qa.report.to_json(result)

    def test_document_is_indented_by_default(self) -> None:
        assert qa.report.to_json(run_result()).startswith(
            '{\n  "schema_version": 10,\n'
        )

    def test_no_indent_gives_a_single_line(self) -> None:
        text = qa.report.to_json(run_result(check(), errored()), indent=None)

        assert "\n" not in text
        assert text.startswith('{"schema_version": 10, ')
