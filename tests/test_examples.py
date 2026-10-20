"""The examples keep working: offline against a fake portal, live on Toronto."""

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType

import pytest
from support.ckan import FakeCkanPortal

import quollara as qa

EXAMPLES = Path(__file__).parents[1] / "examples"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, EXAMPLES / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TORONTO = load("toronto_business_licences")


@pytest.mark.parametrize(
    "phone", ["4166650062", "416-665-0062", "(416) 665-0062", "+1 416 665 0062"]
)
def test_the_phone_pattern_accepts_north_american_numbers(phone: str) -> None:
    assert re.search(TORONTO.PHONE, phone)


@pytest.mark.parametrize("phone", ["None", "CELL", "416665006", "0166650062"])
def test_the_phone_pattern_rejects_everything_else(phone: str) -> None:
    assert not re.search(TORONTO.PHONE, phone)


@pytest.mark.parametrize("code", ["M5V 2T6", "M5V2T6"])
def test_the_postal_code_pattern_accepts_canadian_codes(code: str) -> None:
    assert re.search(TORONTO.POSTAL_CODE, code)


@pytest.mark.parametrize("code", ["L0C", "M5X 1D1", "D1A 1A1", "m5v 2t6", "None"])
def test_the_postal_code_pattern_rejects_everything_else(code: str) -> None:
    assert not re.search(TORONTO.POSTAL_CODE, code)


def test_the_script_runs_against_a_ckan_portal(
    ckan_portal: FakeCkanPortal, tmp_path: Path
) -> None:
    ckan_portal.add_table(
        "business-licences",
        TORONTO.BUSINESS_LICENCES,
        name="Business licences data",
        fields=[
            ("Licence No.", "text"),
            ("Business Phone", "text"),
            ("Licence Address Line 3", "text"),
            ("Ward", "int4"),
            ("Category", "text"),
        ],
        rows=[
            ("B02-1", "4166650062", "M5V 2T6", 5, "TAXI"),
            ("B02-1", "None", "L0C", 30, "TAXI"),
            ("B02-3", None, None, None, "TOW TRUCK"),
        ],
    )

    result = TORONTO.main(ckan_portal.url, tmp_path)

    assert result.check("unique:Licence No.").failing_count == 2
    assert result.check("matches:Business Phone").failing_count == 1
    assert result.check("matches:Licence Address Line 3").failing_count == 1
    assert result.check("between:Ward").failing_count == 1
    assert result.check("row_count").status is qa.Status.PASSED
    assert (tmp_path / "report.html").read_text().startswith("<!DOCTYPE html>")
    report = json.loads((tmp_path / "report.json").read_text())
    assert report == json.loads(qa.report.to_json(result))
    assert result.exported_to is not None
    manifest = json.loads((Path(result.exported_to) / "_manifest.json").read_text())
    assert manifest["run_id"] == report["run_id"]


def test_the_notebook_is_saved_without_outputs() -> None:
    notebook = json.loads((EXAMPLES / "toronto_business_licences.ipynb").read_text())

    code = [cell for cell in notebook["cells"] if cell["cell_type"] == "code"]
    assert code
    assert all(cell["outputs"] == [] for cell in code)
    assert all(cell["execution_count"] is None for cell in code)


@pytest.mark.integration
def test_the_script_runs_against_toronto(tmp_path: Path) -> None:
    result = TORONTO.main(output=tmp_path)

    assert result.row_count is not None
    assert result.row_count > 100_000
    assert result.check("row_count").status is qa.Status.PASSED
    assert all(check.status is not qa.Status.ERROR for check in result.checks)
