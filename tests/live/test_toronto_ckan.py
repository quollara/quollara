import pyarrow as pa
import pytest

from quollara.sources import Ckan

pytestmark = pytest.mark.ckan


PORTAL = "https://ckan0.cf.opendata.inter.prod-toronto.ca"


BUSINESS_LICENCES = "municipal-licensing-and-standards-business-licences-and-permits"


TABLE = "169e90ba-3ae0-43dd-8b2f-919e87002f50"


CSV_EXPORT = "54bddc5e-92d9-4102-89c1-43e82f8f4d2d"


class TestCkan:
    def test_the_business_licences_dataset_offers_a_table_and_files(self) -> None:
        resources = {r.id: r for r in Ckan(PORTAL).resources(BUSINESS_LICENCES)}

        assert resources[TABLE].kind == "table"
        assert resources[CSV_EXPORT].kind == "file"

    def test_the_table_retains_text_and_declares_the_types_checks_use(self) -> None:
        portal = Ckan(PORTAL)

        table = portal.resource(TABLE).snapshot()
        export = portal.resource(CSV_EXPORT, schema={"Ward": pa.int64()}).snapshot()

        assert table.table.num_rows > 100_000
        assert "_id" not in table.table.column_names
        assert table.table.schema.field("Ward").type == pa.string()
        assert table.table.schema.field("Issued").type == pa.string()
        assert table.schema.field("Ward").type == pa.int64()
        assert table.schema.field("Issued").type == pa.date32()
        assert export.table.schema.field("Ward").type == pa.string()
        assert export.schema.field("Ward").type == pa.int64()
        assert table.info.source == f"{PORTAL}/datastore/dump/{TABLE}"
        # The CSV export is written from the table after each refresh.
        assert export.table.num_rows == table.table.num_rows
