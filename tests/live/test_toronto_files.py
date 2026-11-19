import pyarrow as pa

from quollara.formats import Csv
from quollara.sources import File

# The business licences CSV export, regenerated after each daily refresh.
BUSINESS_LICENCES_CSV = (
    "https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/"
    "57b2285f-4f80-45fb-ae3e-41a02c3a137f/resource/"
    "54bddc5e-92d9-4102-89c1-43e82f8f4d2d/download/business-licences-data.csv"
)


class TestFile:
    def test_the_export_is_complete_and_declares_the_types_checks_use(self) -> None:
        dataset = File(BUSINESS_LICENCES_CSV, format=Csv(schema={"Ward": pa.int64()}))

        snapshot = dataset.snapshot()

        assert snapshot.table.num_rows > 100_000
        assert snapshot.table.schema.field("Ward").type == pa.string()
        assert snapshot.schema.field("Ward").type == pa.int64()
        assert snapshot.table.schema.field("Licence No.").type == pa.string()
        assert snapshot.info.source == BUSINESS_LICENCES_CSV
        assert snapshot.info.modified_at is not None
        assert snapshot.info.fingerprint is not None
