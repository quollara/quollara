"""Runtimes under test. Every runtime must pass the whole conformance suite."""

from collections.abc import Callable

import pytest

from quollara.core.runtime import Runtime
from quollara.runtimes.polars import PolarsRuntime

RUNTIME_FACTORIES: dict[str, Callable[[], Runtime]] = {
    "polars": PolarsRuntime,
}


# Module scope: runtimes are stateless, and Hypothesis-driven tests cannot use
# function-scoped fixtures.
@pytest.fixture(
    params=[
        pytest.param(name, marks=getattr(pytest.mark, name))
        for name in sorted(RUNTIME_FACTORIES)
    ],
    scope="module",
)
def runtime(request: pytest.FixtureRequest) -> Runtime:
    return RUNTIME_FACTORIES[request.param]()
