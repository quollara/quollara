"""Checks that an installed Quollara works, before a release is published.

The release workflow installs the wheel it built into a clean environment
and runs this script there, on each Python version the package supports. It
checks that the installed version is the release's, that the package's data
files are installed, and that a small suite, the one of docs/reports.md,
gives its documented result and a valid run record. The suite's data is in
memory, so a release does not depend on the network.

Run it with the Python that has the wheel installed::

    python .github/scripts/smoke_test.py 0.1.0
"""

from __future__ import annotations

import argparse
import json
import sys
from importlib import resources

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

# The suite of docs/reports.md fails each of its three checks on one row.
_ORDERS_FAILING = {
    "not_null:order_id": 1,
    "between:quantity": 1,
    "in_set:status": 1,
}


def problems(version: str) -> list[str]:
    """Returns what is wrong with the installed package, if anything.

    Args:
        version: The version being released, such as ``0.1.0``.

    Returns:
        One sentence for each problem found; empty when the package works.
    """
    found: list[str] = []
    if qa.__version__ != version:
        found.append(f"quollara.__version__ is {qa.__version__}, not {version}")
    if not resources.files("quollara").joinpath("py.typed").is_file():
        found.append("the package has no py.typed marker")

    result = qa.run(_orders(), runtime=PolarsRuntime())
    if result.quollara_version != version:
        found.append(f"the run records version {result.quollara_version}")
    failing = {check.check_id: check.failing for check in result.checks}
    if result.status.value != "failed" or failing != _ORDERS_FAILING:
        found.append(
            f"the orders suite gave {result.status.value} with failing rows "
            f"{failing}, not failed with {_ORDERS_FAILING}"
        )
    try:
        qa.records.validate(json.loads(qa.report.to_json(result)))
    except ValueError as error:
        found.append(f"the orders suite's run record is not valid: {error}")
    return found


def _orders() -> qa.Suite:
    """Returns the orders suite of docs/reports.md."""
    orders = qa.sources.InMemory(
        {
            "order_id": [1, 2, 3, None],
            "quantity": [5, 2, 250, 1],
            "status": ["new", "paid", "lost", "paid"],
        },
        name="orders",
    )
    return qa.Suite(
        "orders",
        dataset=orders,
        checks=[
            qa.rules.NotNull("order_id"),
            qa.rules.Between("quantity", 1, 100),
            qa.rules.InSet("status", ["new", "paid", "shipped"]),
        ],
    )


def main(argv: list[str] | None = None) -> int:
    """Checks the installed package and prints each problem found.

    Args:
        argv: The command's arguments; the process's when None.

    Returns:
        The exit status: 0 when the package works, 1 otherwise.
    """
    parser = argparse.ArgumentParser(
        description="Checks that an installed Quollara works."
    )
    parser.add_argument("version", help="the version being released, such as 0.1.0")
    found = problems(parser.parse_args(argv).version)
    for problem in found:
        print(problem, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
