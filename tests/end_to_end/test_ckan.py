import pytest
from support.ckan import FakeCkanPortal
from support.text_report import section

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

pytestmark = pytest.mark.ckan


class TestCkanSource:
    def test_a_ckan_table_is_checked_with_its_declared_types(
        self,
        ckan_portal: FakeCkanPortal,
    ) -> None:
        ckan_portal.add_table(
            "licences",
            "table-1",
            name="Licences data",
            fields=[("Licence No.", "text"), ("Ward", "int4")],
            rows=[("B02-4741962", 5), ("B02-4728645", 31), (None, None)],
        )
        licences = qa.sources.Ckan(ckan_portal.url).resources("licences")[0]
        suite = qa.Suite(
            "licences",
            dataset=licences,
            checks=[qa.rules.NotNull("Licence No."), qa.rules.Between("Ward", 1, 25)],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.dataset == "Licences data"
        assert result.check("not_null:Licence No.").failing == 1
        # No schema= was needed: the portal declares Ward an integer.
        assert result.check("between:Ward").failing == 1
        assert result.source is not None
        assert result.source.name == f"{ckan_portal.url}/datastore/dump/table-1"
        data = section(qa.report.to_text(result, width=300), "Data")
        assert data["Source"] == f"{ckan_portal.url}/datastore/dump/table-1"
        assert "Data as of" in data
