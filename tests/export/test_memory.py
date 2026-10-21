from quollara.export import Memory


class TestMemory:
    def test_location_and_limit(self) -> None:
        assert Memory().location == "memory"
        assert Memory().limit is None
        assert Memory(limit=5).limit == 5
