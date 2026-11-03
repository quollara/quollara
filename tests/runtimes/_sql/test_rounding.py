from quollara.runtimes._sql.rounding import double, finite_limit, sizes


class TestSizes:
    def test_adds_the_absolute_values_left_to_right(self) -> None:
        assert sizes(["a", "b", "c"]) == "((ABS(a) + ABS(b)) + ABS(c))"

    def test_uses_the_engines_addition(self) -> None:
        added = sizes(["a", "b"], lambda x, y: f"SAFE_ADD({x}, {y})")

        assert added == "SAFE_ADD(ABS(a), ABS(b))"

    def test_no_values_have_no_size(self) -> None:
        assert sizes([]) == "0E0"


class TestDouble:
    def test_writes_the_exact_float(self) -> None:
        assert (
            double(3 * 2.0**-53, "DOUBLE") == "CAST(3.3306690738754696e-16 AS DOUBLE)"
        )
        assert finite_limit("FLOAT64") == "CAST(1.7976931348623157e+308 AS FLOAT64)"
