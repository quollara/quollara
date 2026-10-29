import pytest

from quollara.core.errors import ErrorType, ExecutionError, SourceError
from quollara.sources._engine import UNMAPPED, Meaning, engine_error


class DriverError(Exception):
    """An engine driver's error, whose text can quote the data."""


class TestEngineError:
    def test_names_the_engines_code(self) -> None:
        error = engine_error(
            "Trino", "TABLE_NOT_FOUND", Meaning(ErrorType.NOT_FOUND), DriverError("x")
        )

        assert str(error) == "Trino reported TABLE_NOT_FOUND"
        assert (error.error_type, error.engine_code, error.helps) == (
            ErrorType.NOT_FOUND,
            "TABLE_NOT_FOUND",
            None,
        )

    def test_says_what_happened_when_the_code_has_its_own_words(self) -> None:
        meaning = Meaning(
            ErrorType.PERMISSION_DENIED,
            "refused the login",
            "Check the login, its password and the database name.",
        )

        error = engine_error("SQL Server", "28000", meaning, DriverError("x"))

        assert str(error) == "SQL Server refused the login (28000)"
        assert error.helps == "Check the login, its password and the database name."

    def test_names_the_class_when_the_engine_gave_no_code(self) -> None:
        unreachable = Meaning(ErrorType.UNAVAILABLE, "could not be reached")

        assert str(engine_error("Trino", None, unreachable, DriverError())) == (
            "Trino could not be reached (DriverError)"
        )
        assert str(engine_error("Trino", None, UNMAPPED, DriverError())) == (
            "Trino failed (DriverError)"
        )

    def test_never_says_the_engines_text(self) -> None:
        error = engine_error(
            "Spark", "CAST_INVALID_INPUT", UNMAPPED, DriverError("The value 'abc'")
        )

        assert "abc" not in str(error)
        assert error.error_type is None

    @pytest.mark.parametrize("kind", [ExecutionError, SourceError])
    def test_is_the_class_and_carries_the_details_asked_for(
        self, kind: type[ExecutionError] | type[SourceError]
    ) -> None:
        error = engine_error(
            "BigQuery",
            "notFound",
            UNMAPPED,
            DriverError(),
            error=kind,
            details={"job_id": "job-1"},
        )

        assert type(error) is kind
        assert error.details == {"job_id": "job-1"}
