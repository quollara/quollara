"""Files from the reference portal, Toronto Open Data, read over HTTPS."""

import pyarrow as pa
import pytest

from quollara.sources import File

pytestmark = pytest.mark.integration

# The business licences CSV export, regenerated after each daily refresh.
BUSINESS_LICENCES_CSV = (
    "https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/"
    "57b2285f-4f80-45fb-ae3e-41a02c3a137f/resource/"
    "54bddc5e-92d9-4102-89c1-43e82f8f4d2d/download/business-licences-data.csv"
)


def test_the_business_licences_export_is_a_complete_typed_snapshot() -> None:
    dataset = File(BUSINESS_LICENCES_CSV, schema={"Ward": pa.int64()})

    snapshot = dataset.snapshot()

    assert snapshot.table.num_rows > 100_000
    assert snapshot.table.schema.field("Ward").type == pa.int64()
    assert snapshot.table.schema.field("Licence No.").type == pa.string()
    assert snapshot.info.source == BUSINESS_LICENCES_CSV
    assert snapshot.info.modified_at is not None
    assert snapshot.info.sha256 is not None
