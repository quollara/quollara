import hashlib
from pathlib import Path

import pyarrow as pa

import quollara as qa


def test_a_csv_file_is_checked_as_declared(tmp_path: Path) -> None:
    path = tmp_path / "orders.csv"
    path.write_bytes(b"order_id,postal_code,quantity\n1,01234,5\n2,00501,250\n3,,7\n")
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
    assert f"snapshot of {path} · modified " in qa.report.to_text(result, width=300)
