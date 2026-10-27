from quollara.core.sql import unused_identifier


class TestUnusedIdentifier:
    def test_case_folding_and_repeated_collisions_are_avoided(self) -> None:
        assert unused_identifier("_value", ["_VALUE", "__value"]) == "___value"
