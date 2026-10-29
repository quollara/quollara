import pickle

import pytest

from quollara.core.errors import (
    ErrorType,
    ExecutionError,
    QuollaraError,
    SourceError,
    UnsupportedDatasetError,
    cause_of,
    causes,
    details_of,
    engine_code_of,
    error_type_of,
    helps_of,
)


def raised_from(error: BaseException, cause: BaseException) -> BaseException:
    """Returns ``error`` as if raised ``from cause``."""
    try:
        try:
            raise cause
        except BaseException as inner:
            raise error from inner
    except BaseException as outer:
        return outer


def raised_while_handling(error: BaseException, other: BaseException) -> BaseException:
    """Returns ``error`` as if raised while handling ``other``, not from it."""
    try:
        try:
            raise other
        except BaseException:
            raise error  # noqa: B904 - the implicit context is what is tested
    except BaseException as outer:
        return outer


class DriverError(Exception):
    """An error from a library outside Quollara."""


class TestQuollaraError:
    def test_has_no_type_unless_its_raiser_says(self) -> None:
        assert SourceError("no such file").error_type is None
        typed = SourceError("bad row", error_type=ErrorType.INVALID_DATA)
        assert typed.error_type is ErrorType.INVALID_DATA
        assert str(typed) == "bad row"

    def test_a_runtime_refusing_a_dataset_is_not_supported(self) -> None:
        assert UnsupportedDatasetError("no").error_type is ErrorType.NOT_SUPPORTED

    def test_says_nothing_more_unless_its_raiser_does(self) -> None:
        error = SourceError("no such file")

        assert (error.engine_code, error.details, error.helps) == (None, {}, None)
        assert not hasattr(error, "__notes__")

    def test_keeps_the_code_facts_and_advice_its_raiser_gives(self) -> None:
        details = {"http_status": 404}
        error = SourceError(
            "HTTP 404 while requesting resource 'abc'",
            engine_code="Not Found Error",
            details=details,
            helps="Check the requested ID.",
        )
        details["http_status"] = 500

        assert str(error) == "HTTP 404 while requesting resource 'abc'"
        assert (error.engine_code, error.details, error.helps) == (
            "Not Found Error",
            {"http_status": 404},
            "Check the requested ID.",
        )

    def test_shows_its_advice_under_the_message(self) -> None:
        error = SourceError("ZIP archive has 2 file members", helps="Select one.")

        assert error.__notes__ == ["Select one."]

    def test_can_be_pickled_whole(self) -> None:
        error = SourceError(
            "HTTP 404",
            error_type=ErrorType.NOT_FOUND,
            engine_code="Not Found Error",
            details={"http_status": 404},
            helps="Check the requested ID.",
        )

        copy = pickle.loads(pickle.dumps(error))

        assert (str(copy), copy.error_type, copy.engine_code) == (
            "HTTP 404",
            ErrorType.NOT_FOUND,
            "Not Found Error",
        )
        assert (copy.details, copy.helps, copy.__notes__) == (
            {"http_status": 404},
            "Check the requested ID.",
            ["Check the requested ID."],
        )


class TestErrorTypeOf:
    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            (FileNotFoundError("orders.csv"), ErrorType.NOT_FOUND),
            (PermissionError("orders.csv"), ErrorType.PERMISSION_DENIED),
            (TimeoutError(), ErrorType.TIMED_OUT),
            (ConnectionResetError(), ErrorType.UNAVAILABLE),
            (MemoryError(), ErrorType.LIMIT_EXCEEDED),
            (DriverError("job failed"), ErrorType.UNKNOWN),
            (KeyError("x"), ErrorType.UNKNOWN),
        ],
        ids=[
            "missing file",
            "permission",
            "timeout",
            "connection reset",
            "memory",
            "another library",
            "a bug",
        ],
    )
    def test_built_in_classes_say_what_went_wrong(
        self, error: BaseException, expected: ErrorType
    ) -> None:
        assert error_type_of(error) is expected

    def test_a_cause_says_when_its_wrapper_does_not(self) -> None:
        error = raised_from(SourceError("could not reach"), ConnectionRefusedError())

        assert error_type_of(error) is ErrorType.UNAVAILABLE

    def test_the_outermost_error_that_says_wins(self) -> None:
        typed = SourceError("bad row", error_type=ErrorType.INVALID_DATA)

        assert error_type_of(raised_from(typed, FileNotFoundError())) is (
            ErrorType.INVALID_DATA
        )

    def test_an_error_raised_while_handling_another_is_not_caused_by_it(
        self,
    ) -> None:
        error = raised_while_handling(ExecutionError("job failed"), ConnectionError())

        assert isinstance(error.__context__, ConnectionError)
        assert error_type_of(error) is ErrorType.UNKNOWN


class TestEngineCodeOf:
    def test_the_outermost_code_wins(self) -> None:
        inner = SourceError("inner", engine_code="notFound")
        outer = raised_from(SourceError("outer", engine_code="Not Found Error"), inner)

        assert engine_code_of(outer) == "Not Found Error"

    def test_a_cause_gives_its_code_when_its_wrapper_has_none(self) -> None:
        error = raised_from(
            ExecutionError("job failed"), SourceError("x", engine_code="accessDenied")
        )

        assert engine_code_of(error) == "accessDenied"

    def test_is_none_without_a_code(self) -> None:
        assert engine_code_of(raised_from(SourceError("x"), DriverError())) is None


class TestDetailsOf:
    def test_merges_the_chain_with_the_outer_value_winning(self) -> None:
        inner = SourceError("inner", details={"http_status": 500, "job_id": "j1"})
        outer = raised_from(SourceError("outer", details={"http_status": 404}), inner)

        assert details_of(outer) == {"http_status": 404, "job_id": "j1"}

    def test_is_empty_without_details(self) -> None:
        assert details_of(raised_from(SourceError("x"), DriverError())) == {}


class TestHelpsOf:
    def test_the_outermost_advice_wins(self) -> None:
        inner = SourceError("inner", helps="Run again.")
        outer = raised_from(SourceError("outer", helps="Select one."), inner)

        assert helps_of(outer) == "Select one."

    def test_a_cause_gives_its_advice_when_its_wrapper_has_none(self) -> None:
        error = raised_from(SourceError("outer"), SourceError("inner", helps="Wait."))

        assert helps_of(error) == "Wait."

    def test_is_none_without_advice(self) -> None:
        assert helps_of(raised_from(SourceError("x"), DriverError())) is None


class TestCauseOf:
    def test_a_built_in_class_is_named_alone(self) -> None:
        error = raised_from(ExecutionError("could not send"), ConnectionError())

        assert cause_of(error) == "ConnectionError"

    def test_another_class_is_named_with_its_module(self) -> None:
        error = raised_from(ExecutionError("job failed"), DriverError())

        assert cause_of(error) == f"{__name__}.DriverError"

    def test_the_innermost_error_outside_quollara_is_the_cause(self) -> None:
        inner = raised_from(DriverError(), TimeoutError())
        error = raised_from(SourceError("could not read"), inner)

        assert cause_of(error) == "TimeoutError"

    def test_an_error_quollara_found_itself_has_no_cause(self) -> None:
        error = raised_from(SourceError("outer"), SourceError("inner"))

        assert cause_of(error) is None
        assert cause_of(UnsupportedDatasetError("no")) is None

    def test_an_error_that_is_not_quollaras_is_its_own_cause(self) -> None:
        assert cause_of(RuntimeError("socket closed")) == "RuntimeError"


class TestCauses:
    def test_yields_the_chain_outermost_first(self) -> None:
        inner = DriverError()
        middle = raised_from(SourceError("middle"), inner)
        outer = raised_from(QuollaraError("outer"), middle)

        assert list(causes(outer)) == [outer, middle, inner]

    def test_stops_at_a_cycle(self) -> None:
        first, second = SourceError("first"), SourceError("second")
        first.__cause__, second.__cause__ = second, first

        assert list(causes(first)) == [first, second]
