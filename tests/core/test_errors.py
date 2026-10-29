import pytest

from quollara.core.errors import (
    ErrorType,
    ExecutionError,
    QuollaraError,
    SourceError,
    UnsupportedDatasetError,
    cause_of,
    causes,
    error_type_of,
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
