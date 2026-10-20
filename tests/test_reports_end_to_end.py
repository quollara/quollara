import json

import quollara as qa


def test_a_real_run_is_reported_as_text_and_json() -> None:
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

    lines = qa.report.to_text(result).splitlines()
    document = json.loads(qa.report.to_json(result))

    assert lines[0] == "orders: FAILED"
    assert lines[1].startswith("dataset orders · 3 rows · 2 checks: 2 failed · ")
    assert "         1 of 3 rows are null" in lines
    assert "         1 of 2 values do not match" in lines
    assert "failing rows in memory" in lines[:5]
    assert document["schema_version"] == 1
    assert [check["check_id"] for check in document["checks"]] == [
        "not_null:order_id",
        "matches:sku",
    ]


def test_a_real_run_is_reported_as_an_html_page() -> None:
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
    assert "<dt>Snapshot</dt><dd>in-memory dict · taken " in html
    assert "<dt>Failing rows</dt><dd>memory</dd>" in html
