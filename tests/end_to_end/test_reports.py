import json

from support.text_report import section

import quollara as qa


class TestReports:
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
        result = qa.run(suite, failing_rows=qa.export.Memory())

        text = qa.report.to_text(result)
        lines = text.splitlines()
        document = json.loads(qa.report.to_json(result))

        assert lines[0] == "orders: FAILED"
        assert section(text, "Summary") == {
            "Checks": "0 passed, 0 warned, 2 failed, 0 errors (2 checks)",
            "Rows read": "3",
        }
        assert section(text, "Failing rows") == {
            "Saved to": "memory",
            "Rows saved": "2",
        }
        assert "         1 of 3 rows are missing order_id" in lines
        assert "         1 of 2 values do not match" in lines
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

        html = qa.report.to_html(qa.run(suite, failing_rows=qa.export.Memory()))

        assert html.startswith("<!DOCTYPE html>")
        assert "<title>orders: FAILED · Quollara report</title>" in html
        assert '<div class="qa-id">not_null:order_id</div>' in html
        assert '<div class="qa-id">unique:order_id</div>' in html
        assert "<dt>Source</dt><dd>in-memory dict</dd>" in html
        assert "<h2>Failing rows</h2>" in html
        assert "<dt>Saved to</dt><dd>memory</dd>" in html

    def test_show_the_authors_description_and_json_keeps_the_rule(self) -> None:
        pattern = r"^[A-Z]{3}-[0-9]{4}$"
        suite = qa.Suite(
            "orders",
            dataset=qa.sources.InMemory({"sku": ["ABC-1234", "bad"]}, name="orders"),
            checks=[
                qa.rules.Matches("sku", pattern, description="sku is a catalog code")
            ],
        )
        result = qa.run(suite)

        text = qa.report.to_text(result, width=200)
        html = qa.report.to_html(result)
        (check,) = json.loads(qa.report.to_json(result))["checks"]

        assert "sku is a catalog code" in text
        assert '<div class="qa-description">sku is a catalog code</div>' in html
        assert pattern not in text
        assert pattern not in html
        assert check["description"] == "sku is a catalog code"
        assert check["definition"] == f"sku matches '{pattern}'"
