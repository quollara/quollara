"""Runtimes under test. Every runtime must pass the whole conformance suite.

Polars runs in the default suite, as does Spark on a local session. Trino and
SQL Server run with the live tests (``--live``) when their servers are
configured.
BigQuery's jobs are billed, so it runs only when also asked for with
``QUOLLARA_BIGQUERY_CONFORMANCE=1``, and never runs generated data.
"""

from collections.abc import Iterator

import pytest
from hypothesis import HealthCheck, settings
from support.bigquery import bigquery_dataset as bigquery_dataset
from support.bigquery import bigquery_loader, bigquery_storage
from support.runtime import NativeRuntime
from support.spark import spark_loader, spark_storage
from support.spark import spark_session as spark_session
from support.sqlserver import finite_floats, sqlserver_loader, sqlserver_storage
from support.sqlserver import (
    sqlserver_connection_string as sqlserver_connection_string,
)
from support.trino import trino_connect as trino_connect
from support.trino import trino_loader, trino_storage

from quollara.core import ir
from quollara.core.runtime import Runtime
from quollara.runtimes.bigquery import BigQueryRuntime
from quollara.runtimes.polars import PolarsRuntime
from quollara.runtimes.spark import SparkRuntime
from quollara.runtimes.sqlserver import SQLServerRuntime
from quollara.runtimes.trino import TrinoRuntime

RUNTIMES = [
    pytest.param("polars", marks=pytest.mark.polars),
    pytest.param("spark", marks=pytest.mark.spark),
    pytest.param("trino", marks=[pytest.mark.trino, pytest.mark.live]),
    pytest.param("sqlserver", marks=[pytest.mark.sqlserver, pytest.mark.live]),
    pytest.param("bigquery", marks=[pytest.mark.bigquery, pytest.mark.live]),
]

# Gaps the shared suite found in a runtime, by runtime and test id: the
# runtime reports an error instead of a value. Strict, so a fix fails the run
# until its entry is removed.
KNOWN_GAPS = {
    (
        "trino",
        "test_same_family_comparisons_are_exact_across_widths_and_scales"
        "[trino-left_type4-right_type4-left4-right4-True]",
    ): "trino overflows comparing decimal(38, 0) with decimal(38, 38)",
    (
        "trino",
        "test_struct_paths_preserve_nulls_at_each_depth[trino-32]",
    ): "trino exceeds its 60 s query limit transferring 32-level structs",
    (
        "sqlserver",
        "test_subtraction_overflow_is_outside_every_finite_tolerance[sqlserver]",
    ): "sqlserver raises an overflow error where a float difference is infinite",
}

# Generated data costs milliseconds per example on Polars, and about a tenth
# of a second in an engine, so engines draw fewer examples from each profile.
ENGINE_EXAMPLES = {"fast": 15, "thorough": 100}


# Module scope: runtimes are stateless, and Hypothesis-driven tests cannot use
# function-scoped fixtures.
@pytest.fixture(params=RUNTIMES, scope="module")
def runtime(request: pytest.FixtureRequest) -> Runtime:
    match request.param:
        case "polars":
            return PolarsRuntime()
        case "spark":
            session = request.getfixturevalue("spark_session")
            return NativeRuntime(SparkRuntime(), spark_loader(session), spark_storage)
        case "trino":
            connect = request.getfixturevalue("trino_connect")
            return NativeRuntime(TrinoRuntime(), trino_loader(connect), trino_storage)
        case "sqlserver":
            connection = request.getfixturevalue("sqlserver_connection_string")
            return NativeRuntime(
                SQLServerRuntime(),
                sqlserver_loader(connection),
                sqlserver_storage,
                unsupported=(ir.RegexMatch,),
                narrow=finite_floats,
            )
        case "bigquery":
            client, dataset = request.getfixturevalue("bigquery_dataset")
            loader = bigquery_loader(client, dataset)
            return NativeRuntime(BigQueryRuntime(), loader, bigquery_storage)
    raise AssertionError(request.param)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        callspec = getattr(item, "callspec", None)
        name = callspec.params.get("runtime") if callspec is not None else None
        for (runtime, test), reason in KNOWN_GAPS.items():
            if runtime == name and item.name == test:
                item.add_marker(pytest.mark.xfail(reason=reason, strict=True))
        function = getattr(item, "function", None)
        if name == "bigquery" and getattr(function, "is_hypothesis_test", False):
            item.add_marker(pytest.mark.skip(reason="bigquery jobs are billed"))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Iterator[None]:
    """Caps the generated examples an engine runs, for this test only."""
    test = getattr(item, "function", None)
    callspec = getattr(item, "callspec", None)
    name = callspec.params.get("runtime") if callspec is not None else None
    engine = name not in (None, "polars")
    if not engine or not getattr(test, "is_hypothesis_test", False):
        return (yield)
    # Hypothesis reads a test's settings from it each time the test runs.
    profile = settings.get_current_profile_name()
    original = test._hypothesis_internal_use_settings  # type: ignore[union-attr]
    examples = min(original.max_examples, ENGINE_EXAMPLES.get(profile, 15))
    # An engine refuses data it cannot hold by design, so with few examples
    # Hypothesis can find too many filtered out; every kept one is checked.
    suppressed = [*original.suppress_health_check, HealthCheck.filter_too_much]
    test._hypothesis_internal_use_settings = settings(  # type: ignore[union-attr]
        original, max_examples=examples, suppress_health_check=suppressed
    )
    try:
        return (yield)
    finally:
        test._hypothesis_internal_use_settings = original  # type: ignore[union-attr]
