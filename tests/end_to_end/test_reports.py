import json
import sqlite3
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from support.text_report import section

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime


class TestReports:
    def test_saved_history_distinguishes_rule_changes_wording_and_data_repairs(
        self, tmp_path: Path
    ) -> None:
        from support.definitions import BETWEEN_VERSION, between_definition

        source = tmp_path / "orders.csv"
        saved = []
        relaxed = between_definition(high=200)["check_version"]
        expected_versions = [BETWEEN_VERSION, relaxed, BETWEEN_VERSION, BETWEEN_VERSION]
        for label, quantity, high, description in [
            ("original", 150, 100, None),
            ("rule_relaxed", 150, 200, None),
            ("reworded", 150, 100, "Quantity is reasonable"),
            ("data_repaired", 90, 100, None),
        ]:
            source.write_text(f"quantity\n{quantity}\n")
            suite = qa.Suite(
                "orders",
                dataset=qa.sources.File(
                    source, format=qa.formats.Csv(schema={"quantity": pa.int64()})
                ),
                checks=[qa.rules.Between("quantity", 1, high, description=description)],
            )
            path = tmp_path / f"{label}.json"
            path.write_text(qa.report.to_json(qa.run(suite, runtime=PolarsRuntime())))
            saved.append(json.loads(path.read_text()))
        source.unlink()
        assert [row["checks"][0]["check_version"] for row in saved] == expected_versions
        assert [row["run"]["status"] for row in saved] == [
            "failed",
            "passed",
            "failed",
            "passed",
        ]
        fingerprints = [row["run"]["source_fingerprint"] for row in saved]
        assert fingerprints[0] == fingerprints[1] == fingerprints[2]
        assert fingerprints[0] != fingerprints[3]
        restored = {}
        for name, table in qa.records.to_tables(saved).items():
            path = tmp_path / f"{name}.parquet"
            pq.write_table(table, path)
            restored[name] = pq.read_table(path)
        with sqlite3.connect(":memory:") as database:
            database.execute(
                "CREATE TABLE checks (check_id TEXT, check_version TEXT, status TEXT)"
            )
            database.execute(
                "CREATE TABLE definitions (check_version TEXT PRIMARY KEY, "
                "rule_type TEXT, revision INTEGER, definition TEXT)"
            )
            database.executemany(
                "INSERT INTO checks VALUES (?, ?, ?)",
                [
                    (row["check_id"], row["check_version"], row["status"])
                    for row in restored["check_results"].to_pylist()
                ],
            )
            database.executemany(
                "INSERT INTO definitions VALUES (?, ?, ?, ?)",
                [
                    (
                        row["check_version"],
                        row["rule_type"],
                        row["revision"],
                        row["definition"],
                    )
                    for row in restored["check_definitions"].to_pylist()
                ],
            )
            # A definition is readable: the bound each version required is
            # one plain field away.
            rows = database.execute(
                "SELECT check_id, check_version, count(*), sum(status = 'passed'), "
                "revision, json_extract(definition, '$.fields.high') FROM checks "
                "JOIN definitions USING (check_version) "
                "GROUP BY check_id, check_version, revision ORDER BY count(*) DESC"
            ).fetchall()
        assert rows == [
            ("between:quantity", BETWEEN_VERSION, 3, 1, 1, 100),
            ("between:quantity", relaxed, 1, 1, 1, 200),
        ]
        assert "Quantity is reasonable" in qa.report.to_text(saved[2])

    def test_saved_records_reopen_and_become_tables_after_the_source_is_gone(
        self, tmp_path: Path
    ) -> None:
        source = tmp_path / "orders.csv"
        source.write_text('quantity\n5\n250\n""\nPRIVATE_BAD_VALUE\nN/A\n')
        suite = qa.Suite(
            "orders",
            dataset=qa.sources.File(
                source, format=qa.formats.Csv(schema={"quantity": pa.int64()})
            ),
            checks=[qa.rules.Between("quantity", 1, 100)],
        )
        result = qa.run(suite, runtime=PolarsRuntime())
        before_text = qa.report.to_text(result)
        before_html = qa.report.to_html(result)
        saved = tmp_path / "run.json"
        saved.write_text(qa.report.to_json(result), encoding="utf-8")
        source.unlink()

        document = json.loads(saved.read_text(encoding="utf-8"))
        qa.records.validate(document)
        assert qa.report.to_text(document) == before_text
        assert qa.report.to_html(document) == before_html
        assert "PRIVATE_BAD_VALUE" not in saved.read_text(encoding="utf-8")
        assert "PRIVATE_BAD_VALUE" not in before_text + before_html

        tables = qa.records.to_tables([document])
        checks = tables["check_results"]
        assert checks.select(
            ["passing", "failing", "skipped", "invalid"]
        ).to_pylist() == [
            {"passing": 1, "failing": 1, "skipped": 1, "invalid": 2},
        ]
        assert pc.sum(checks["invalid"]).as_py() == 2
        warning = tables["warnings"].to_pylist()[0]
        assert json.loads(warning["details"])["invalid"] == 2
        assert tables["runs"]["rows_read"].to_pylist() == [5]
        for name, table in tables.items():
            path = tmp_path / f"{name}.parquet"
            pq.write_table(table, path)
            assert pq.read_table(path).equals(table)

    def test_a_saved_failed_read_keeps_unknown_counts_and_not_run_checks(
        self, tmp_path: Path
    ) -> None:
        suite = qa.Suite(
            "missing orders",
            dataset=qa.sources.File(tmp_path / "missing.csv"),
            checks=[qa.rules.NotNull("quantity")],
        )
        document = json.loads(qa.report.to_json(qa.run(suite, runtime=PolarsRuntime())))
        tables = qa.records.to_tables([document])

        assert tables["runs"]["rows_read"].to_pylist() == [None]
        assert tables["runs"]["source_kind"].to_pylist() == [None]
        assert tables["runs"]["status"].to_pylist() == ["error"]
        assert tables["check_results"]["status"].to_pylist() == ["not_run"]
        assert tables["check_results"]["invalid"].to_pylist() == [None]
        assert tables["warnings"].num_rows == 0
        # Empty, it keeps its columns.
        assert tables["warnings"].schema.names == [
            "run_id",
            "suite",
            "delivery_key",
            "started_at",
            "position",
            "step",
            "type",
            "raised_by",
            "cause",
            "engine_code",
            "message",
            "details",
        ]
        assert "missing orders: ERROR" in qa.report.to_text(document)

    def test_a_real_run_is_reported_as_text_and_json(self) -> None:
        data = {"order_id": [1, 2, None], "sku": ["ABC-1234", "bad", None]}
        suite = qa.Suite(
            "orders",
            dataset=qa.sources.InMemory(data, name="orders"),
            checks=[
                qa.rules.NotNull("order_id"),
                qa.rules.Matches("sku", r"^[A-Z]{3}-[0-9]{4}$"),
            ],
        )
        result = qa.run(suite, runtime=PolarsRuntime(), failing_rows=qa.FailingRows())

        text = qa.report.to_text(result)
        lines = text.splitlines()
        document = json.loads(qa.report.to_json(result))

        assert lines[0] == "orders: FAILED"
        assert section(text, "Summary") == {
            "Checks": "0 passed, 0 warned, 2 failed, 0 errors (2 checks)",
            "Rows read": "3",
            "Suite version": document["run"]["suite_version"][:12],
        }
        assert "Failing rows" not in lines
        assert "         1 of 3 rows is missing order_id" in lines
        assert "         1 of 2 values does not match" in lines
        assert "         1 row skipped: sku is missing" in lines
        assert document["schema_version"] == 1
        assert [
            (check["check_id"], check["skipped"], check["missing_columns"])
            for check in document["checks"]
        ] == [("not_null:order_id", 0, []), ("matches:sku", 1, ["sku"])]

    def test_a_real_run_is_reported_as_an_html_page(self) -> None:
        data = {"order_id": [1, 2, None], "sku": ["ABC-1234", "bad", None]}
        suite = qa.Suite(
            "orders",
            dataset=qa.sources.InMemory(data, name="orders"),
            checks=[qa.rules.NotNull("order_id"), qa.rules.Unique("order_id")],
        )

        html = qa.report.to_html(
            qa.run(suite, runtime=PolarsRuntime(), failing_rows=qa.FailingRows())
        )

        assert html.startswith("<!DOCTYPE html>")
        assert "<title>orders: FAILED · Quollara report</title>" in html
        assert '<div class="qa-id">not_null:<wbr>order_id</div>' in html
        assert '<div class="qa-id">unique:<wbr>order_id</div>' in html
        assert "<dt>Source</dt><dd>in-memory dict</dd>" in html
        assert "<h2>Failing rows</h2>" not in html

    def test_show_the_authors_description_and_json_keeps_the_rule(self) -> None:
        pattern = r"^[A-Z]{3}-[0-9]{4}$"
        suite = qa.Suite(
            "orders",
            dataset=qa.sources.InMemory({"sku": ["ABC-1234", "bad"]}, name="orders"),
            checks=[
                qa.rules.Matches("sku", pattern, description="sku is a catalog code")
            ],
        )
        result = qa.run(suite, runtime=PolarsRuntime())

        text = qa.report.to_text(result, width=200)
        html = qa.report.to_html(result)
        (check,) = json.loads(qa.report.to_json(result))["checks"]

        assert "sku is a catalog code" in text
        assert '<div class="qa-description">sku is a catalog code</div>' in html
        assert pattern not in text
        assert pattern not in html
        assert check["description"] == "sku is a catalog code"
        assert (
            check["statement"]
            == f"sku matches '{pattern}'. Rows missing sku are skipped."
        )
