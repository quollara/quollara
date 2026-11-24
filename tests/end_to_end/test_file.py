import hashlib
import json
from pathlib import Path

import pyarrow as pa
from support.text_report import section

import quollara as qa
from quollara.core import ir
from quollara.runtimes.polars import PolarsRuntime

ORDERS = (
    "order_id,quantity,shipped\n"
    "1,5,2025-01-02\n"
    "2,N/A,2025-01-03\n"
    "3,,2025-13-01\n"
    "4,250,2025-01-04\n"
    "5,abc,\n"
)


class TestFileSource:
    def test_a_filtered_run_keeps_the_fingerprint_of_the_whole_file(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.csv"
        original = b"id,status\n1,paid\n2,pending\n"
        changed = original + b"3,pending\n"
        suite = qa.Suite(
            "paid orders",
            dataset=qa.sources.File(path),
            where=ir.col("status").eq("paid"),
            checks=[qa.rules.NotNull("id")],
        )

        path.write_bytes(original)
        before = qa.run(suite, runtime=PolarsRuntime())
        path.write_bytes(changed)
        after = qa.run(suite, runtime=PolarsRuntime())

        # An out-of-scope row changes the file version, not these check counts.
        for result in (before, after):
            assert result.row_count == 1
            assert result.check("not_null:id").passing == 1
            assert result.source is not None
            assert result.source.fingerprint_kind is qa.FingerprintKind.SHA256
            assert result.source.fingerprint_covers is qa.FingerprintCovers.FILE
        assert before.source is not None
        assert after.source is not None
        assert before.source.fingerprint == hashlib.sha256(original).hexdigest()
        assert after.source.fingerprint == hashlib.sha256(changed).hexdigest()
        assert before.source.fingerprint != after.source.fingerprint

    def test_a_value_its_type_cannot_hold_makes_only_its_row_invalid(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.csv"
        path.write_text(ORDERS)
        schema: dict[str, pa.DataType] = {
            "quantity": pa.int64(),
            "shipped": pa.date32(),
        }
        suite = qa.Suite(
            "orders",
            dataset=qa.sources.File(path, format=qa.formats.Csv(schema=schema)),
            checks=[
                qa.rules.NotNull("quantity"),
                qa.rules.Between("quantity", 1, 100),
                qa.rules.NotNull("shipped"),
                qa.rules.NotNull(
                    "order_id", where=ir.col("quantity").gt(0), name="scoped"
                ),
            ],
        )
        failures = qa.FailingRows()

        result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)

        counts = {
            check.check_id: (check.passing, check.failing, check.skipped, check.invalid)
            for check in result.checks
        }
        # The handoff's example, row by row: N/A and abc are invalid, the
        # empty quantity is missing, 2025-13-01 is not a date.
        assert counts == {
            "not_null:quantity": (2, 1, 0, 2),
            "between:quantity": (1, 1, 1, 2),
            "not_null:shipped": (3, 1, 0, 1),
            # Its where= cannot read the two invalid quantities.
            "scoped": (2, 0, 0, 2),
        }
        assert result.check("scoped").applies_to == 4
        assert [w.details for w in result.warnings] == [
            {
                "column": "quantity",
                "invalid": 2,
                "values": 5,
                "expected": "a valid int64",
            },
            {
                "column": "shipped",
                "invalid": 1,
                "values": 5,
                "expected": "a valid date32[day]",
            },
        ]
        # A wide report, so that each line is whole.
        text = qa.report.to_text(result, width=2000)
        assert result.warnings[0].message == (
            "2 of 5 values in quantity are not a valid int64. If it marks a "
            "missing value, list it for the column in the suite's missing=; "
            "otherwise fix the data."
        )
        assert f"  Warning           {result.warnings[0].message}" in text
        assert "         2 rows invalid: quantity is not a valid int64" in text
        # No record or report quotes a value; the invalid rows keep them.
        for shared in (
            json.dumps(result.to_dict()),
            text,
            qa.report.to_html(result),
            qa.report.to_json(result),
        ):
            for value in ("N/A", "abc", "2025-13-01"):
                assert value not in shared
        invalid = failures.invalid("between:quantity")
        assert invalid.column("quantity").to_pylist() == ["N/A", "abc"]

    def test_a_marker_the_suite_lists_is_missing_not_invalid(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "orders.csv"
        path.write_text(ORDERS)
        source = qa.sources.File(
            path, format=qa.formats.Csv(schema={"quantity": pa.int64()})
        )
        suite = qa.Suite(
            "orders",
            dataset=source,
            checks=[qa.rules.Between("quantity", 1, 100)],
            missing=qa.Missing([qa.NAN], quantity=["N/A"]),
        )

        check = qa.run(suite, runtime=PolarsRuntime()).checks[0]

        # A row moves between counts, never into two.
        assert (check.passing, check.failing, check.skipped, check.invalid) == (
            1,
            1,
            2,
            1,
        )

    def test_a_csv_file_is_checked_as_declared(self, tmp_path: Path) -> None:
        path = tmp_path / "orders.csv"
        path.write_bytes(
            b"order_id,postal_code,quantity\n1,01234,5\n2,00501,250\n3,,7\n"
        )
        orders = qa.sources.File(
            path, format=qa.formats.Csv(schema={"quantity": pa.int64()})
        )
        suite = qa.Suite(
            "orders",
            dataset=orders,
            checks=[
                qa.rules.Matches("postal_code", "^[0-9]{5}$"),
                qa.rules.Between("quantity", 1, 100),
                qa.rules.Between("order_id", 1, 10),
            ],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        # Leading zeros survive because undeclared columns are text.
        assert result.check("matches:postal_code").status is qa.Status.PASSED
        assert result.check("between:quantity").failing == 1
        # A numeric check on an undeclared column says why it cannot run.
        undeclared = result.check("between:order_id")
        assert undeclared.status is qa.Status.ERROR
        assert undeclared.error is not None
        assert "col('order_id') (string)" in undeclared.error.message
        assert result.source is not None
        assert result.source.name == str(path)
        assert (
            result.source.fingerprint == hashlib.sha256(path.read_bytes()).hexdigest()
        )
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

        as_value = qa.run(
            qa.Suite("s", dataset=qa.sources.File(path), checks=[rule]),
            runtime=PolarsRuntime(),
        )
        as_missing = qa.run(
            qa.Suite(
                "s",
                dataset=qa.sources.File(path),
                checks=[rule],
                missing=qa.Missing([qa.NAN], **{rule.column: ["None"]}),
            ),
            runtime=PolarsRuntime(),
        )

        assert as_value.check(rule).failing == 1
        assert as_value.check(rule).message == "1 of 2 values does not match"
        assert as_missing.check(rule).failing == 0
