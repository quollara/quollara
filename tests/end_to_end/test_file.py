import hashlib
from pathlib import Path

import pyarrow as pa
from support.text_report import section

import quollara as qa


class TestFileSource:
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
        assert result.check("between:quantity").failing_count == 1
        # A numeric check on an undeclared column says why it cannot run.
        undeclared = result.check("between:order_id")
        assert undeclared.status is qa.Status.ERROR
        assert undeclared.error is not None
        assert "col('order_id') (string)" in undeclared.error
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

        assert as_value.check(rule).failing_count == 1
        assert as_value.check(rule).message == "1 of 2 values do not match"
        assert as_missing.check(rule).failing_count == 0
