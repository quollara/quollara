"""Every Python example in the README runs, so the guide stays correct.

Blocks run in order, sharing one namespace, as a reader would run them. A
block that needs the network or cloud storage is preceded by a
``<!-- skip: ... -->`` comment, which GitHub does not display.
"""

import re
import sys
import types
from pathlib import Path

import pytest

import quollara as qa

README = Path(__file__).parents[1] / "README.md"
BLOCK = re.compile(
    r"(?P<skip><!-- skip: [^>]*-->\n)?```python\n(?P<code>.*?)```", re.DOTALL
)


def runnable_blocks() -> list[str]:
    return [m["code"] for m in BLOCK.finditer(README.read_text()) if not m["skip"]]


def test_every_runnable_readme_block_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "orders.csv").write_text("order_id,quantity\n1,5\n2,250\n")
    # A module, so that dataclasses defined in the README can resolve their
    # class variables as they would in a reader's own module.
    module = types.ModuleType("readme")
    monkeypatch.setitem(sys.modules, "readme", module)
    blocks = runnable_blocks()

    for code in blocks:
        exec(compile(code, str(README), "exec"), module.__dict__)

    assert len(blocks) >= 8
    assert (tmp_path / "failures" / "orders.parquet").exists()


def normalized(report: str) -> list[str]:
    # Times, run IDs, and durations differ between runs; nothing else does.
    report = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00", "<time>", report)
    report = re.sub(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", "<id>", report)
    report = re.sub(r"(Duration +)[0-9.]+ s$", r"\1<duration>", report, flags=re.M)
    return [line.rstrip() for line in report.strip("\n").splitlines()]


def test_the_quickstart_output_is_what_a_real_run_shows() -> None:
    module = types.ModuleType("readme_quickstart")
    exec(compile(runnable_blocks()[0], str(README), "exec"), module.__dict__)
    result = module.__dict__["result"]
    assert isinstance(result, qa.RunResult)
    documented = README.read_text().split("```text\n", 1)[1].split("```", 1)[0]

    assert normalized(documented) == normalized(qa.report.to_text(result, width=88))


def test_the_testing_output_is_what_evaluate_shows() -> None:
    section = README.read_text().split("## Testing your checks", 1)[1]
    code = BLOCK.search(section)
    assert code is not None
    module = types.ModuleType("readme_testing")
    exec("import quollara as qa\nfrom quollara.core import ir", module.__dict__)
    exec(compile(code["code"], str(README), "exec"), module.__dict__)
    documented = section.split("```text\n", 1)[1].split("```", 1)[0]

    assert documented.rstrip("\n") == str(module.__dict__["tried"])
