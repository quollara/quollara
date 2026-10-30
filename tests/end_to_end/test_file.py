import hashlib
import json
from pathlib import Path

import pyarrow as pa
from support.text_report import section

import quollara as qa
from quollara.core import ir


class TestFileSource:
    def test_a_column_a_value_does_not_fit_blocks_only_its_checks(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "licences.csv"
        path.write_bytes(b"licence,ward\nB02-1,5\n,N/A\nB02-3,30\n")
        suite = qa.Suite(
            "licences",
            dataset=qa.sources.File(path, schema={"ward": pa.int64()}),
            checks=[
                qa.rules.NotNull("licence"),
                qa.rules.Between("ward", 1, 25),
                qa.rules.NotNull("licence", where=ir.col("ward").gt(0), name="scoped"),
            ],
        )

        failures = qa.FailingRows()

        result = qa.run(suite, failing_rows=failures)

        reason = (
            "a value is not a valid int64, so the column was read as text; if "
            "it marks a missing value, list it in null_values="
        )
        error = f"column 'ward' could not be read as declared: {reason}"
        assert result.check("not_null:licence").status is qa.Status.FAILED
        # The file could not be read as declared, so the error is the data's.
        for check_id, said in [("between:ward", error), ("scoped", f"where=: {error}")]:
            checked = result.check(check_id).error
            assert checked is not None
            assert (checked.type, checked.raised_by) == (
                qa.ErrorType.INVALID_DATA,
                "File",
            )
            assert checked.message == (
                f"Could not compute the check: {said}. Fix the data and run again."
            )
        [warning] = result.warnings
        assert warning == qa.ErrorInfo(
            qa.Step.READ,
            qa.ErrorType.INVALID_DATA,
            "File",
            f"Could not read column 'ward' as declared: {reason}. "
            "Fix the data and run again.",
            details={"column": "ward"},
        )
        assert result.status is qa.Status.ERROR
        assert result.error is None
        # A wide report, so that the message is on one line.
        text = qa.report.to_text(result, width=2000)
        assert section(text, "Data")["Warning"] == warning.message
        # No record or report quotes the value; the failing rows keep it.
        for shared in (
            json.dumps(result.to_dict()),
            text,
            qa.report.to_html(result),
            qa.report.to_json(result),
        ):
            assert "N/A" not in shared
        rows = failures.for_check("not_null:licence")
        assert rows.column("ward").to_pylist() == ["N/A"]

    def test_a_csv_file_is_checked_as_declared(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.csv"
        path.write_bytes(
            b"order_id,postal_code,quantity\n1,01234,5\n2,00501,250\n3,,7\n"
        )
        orders = qa.sources.File(path, schema={"quantity": pa.int64()})
        suite = qa.Suite(
            "orders",
            dataset=orders,
            checks=[
                qa.rules.Matches("postal_code", "^[0-9]{5}$"),
                qa.rules.Between("quantity", 1, 100),
                qa.rules.Between("order_id", 1, 10),
            ],
        )

        result = qa.run(suite)

        # Leading zeros survive because undeclared columns are text.
        assert result.check("matches:postal_code").status is qa.Status.PASSED
        assert result.check("between:quantity").failing == 1
        # A numeric check on an undeclared column says why it cannot run.
        undeclared = result.check("between:order_id")
        assert undeclared.status is qa.Status.ERROR
        assert undeclared.error is not None
        assert "col('order_id') (string)" in undeclared.error.message
        assert result.snapshot is not None
        assert result.snapshot.source == str(path)
        assert result.snapshot.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
        data = section(qa.report.to_text(result, width=300), "Data")
        assert data["Source"] == str(path)
        assert "Modified at" in data

    def test_the_text_none_is_a_value_unless_declared_missing(
        self, tmp_path: Path
    ) -> None:
        # Regression from real data: Toronto's business licences hold the text
        # "None" in phone fields, and their own API returns it as text. It is a
        # value to check unless the user says it means missing.
        path = tmp_path / "licences.csv"
        path.write_bytes(b"phone\n4165550100\nNone\n\n")
        rule = qa.rules.Matches("phone", "^[0-9]{10}$")

        as_value = qa.run(qa.Suite("s", dataset=qa.sources.File(path), checks=[rule]))
        as_missing = qa.run(
            qa.Suite(
                "s",
                dataset=qa.sources.File(path, null_values=["None"]),
                checks=[rule],
            )
        )

        assert as_value.check(rule).failing == 1
        assert as_value.check(rule).message == "1 of 2 values do not match"
        assert as_missing.check(rule).failing == 0
