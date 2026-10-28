import pytest

from quollara.core.errors import MissingDependencyError, QuollaraError
from quollara.sources._extras import require


class TestRequire:
    def test_an_installed_module_passes(self) -> None:
        require("pyarrow.parquet", "example", "Example tables")

    @pytest.mark.parametrize(
        "module", ["quollara_absent_driver", "quollara_absent_package.client"]
    )
    def test_a_missing_module_is_refused_with_the_install_command(
        self, module: str
    ) -> None:
        with pytest.raises(MissingDependencyError) as excinfo:
            require(module, "example", "Example tables")
        assert str(excinfo.value) == (
            "Example tables need the example extra: pip install 'quollara[example]'"
        )

    def test_the_refusal_is_also_an_import_error(self) -> None:
        with pytest.raises(MissingDependencyError) as excinfo:
            require("quollara_absent_driver", "example", "Example tables")
        assert isinstance(excinfo.value, ImportError)
        assert isinstance(excinfo.value, QuollaraError)
