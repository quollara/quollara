"""Runtimes under test. Every runtime must pass the whole conformance suite."""

from collections.abc import Callable

import pytest

from quollara.core.runtime import Runtime
from quollara.runtimes.polars import PolarsRuntime

RUNTIME_FACTORIES: dict[str, Callable[[], Runtime]] = {
    "polars": PolarsRuntime,
}


@pytest.fixture(params=sorted(RUNTIME_FACTORIES))
def runtime(request: pytest.FixtureRequest) -> Runtime:
    return RUNTIME_FACTORIES[request.param]()
