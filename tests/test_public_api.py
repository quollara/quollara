import pytest

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime


class TestPublicApi:
    def test_public_names(self) -> None:
        assert set(qa.__all__) == {
            "CheckResult",
            "CheckDefinition",
            "ChecksFailedError",
            "Column",
            "Consistency",
            "Delivery",
            "DeliveryDefinition",
            "DeliveryResult",
            "DeliveryStep",
            "EMPTY",
            "EngineJob",
            "ErrorInfo",
            "ErrorType",
            "FailingRows",
            "FingerprintCovers",
            "FingerprintKind",
            "Kind",
            "Missing",
            "MissingDependencyError",
            "NAN",
            "QuollaraError",
            "RunResult",
            "Schema",
            "SchemaMismatch",
            "Severity",
            "SourceFile",
            "SourceInfo",
            "SourceKind",
            "Status",
            "Step",
            "Suite",
            "SuiteDefinitionError",
            "__version__",
            "delivery",
            "formats",
            "layouts",
            "records",
            "report",
            "rules",
            "run",
            "sources",
            "testing",
        }

    def test_builtin_rules_check_data_values(self) -> None:
        assert set(qa.rules.__all__) == {
            "Absent",
            "AllOrNone",
            "Between",
            "ColumnsAscending",
            "ColumnsEqual",
            "DateFormat",
            "InSet",
            "LengthBetween",
            "Matches",
            "NotInSet",
            "NotMatches",
            "NotNull",
            "Satisfies",
            "SumEquals",
            "Unique",
        }
        assert not hasattr(qa.rules, "RowCount")

    def test_a_suite_runs_with_the_defaults_and_raises_for_failures(self) -> None:
        data = {
            "Licence No.": ["B02-4741962", None, "B02-4807677"],
            "Ward": [5, 25, None],
        }
        suite = qa.Suite(
            "business_licences",
            dataset=qa.sources.InMemory(data, name="licences"),
            checks=[
                qa.rules.NotNull("Licence No."),
                qa.rules.NotNull("Ward", mostly=0.5, severity=qa.Severity.WARN),
            ],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.status is qa.Status.FAILED
        assert result.check("not_null:Licence No.").status is qa.Status.FAILED
        assert result.check("not_null:Ward").status is qa.Status.PASSED
        with pytest.raises(qa.ChecksFailedError) as excinfo:
            result.raise_for_failures()
        assert str(excinfo.value) == (
            "suite 'business_licences' did not pass: 1 of 2 checks did not pass: "
            "not_null:Licence No. (failed)"
        )
