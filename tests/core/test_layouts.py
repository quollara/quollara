from datetime import date, datetime

import pyarrow as pa
import pytest

from quollara.core.layouts import Hive, Names

DAY = date(2026, 11, 12)


class TestHive:
    def test_reads_one_folder_per_column_then_a_file(self) -> None:
        layout = Hive(file_date=pa.date32(), region=pa.string())

        assert layout.match("file_date=2026-11-12/region=eu/part-0.parquet") == {
            "file_date": DAY,
            "region": "eu",
        }

    @pytest.mark.parametrize(
        "path",
        [
            "file_date=2026-11-12/part-0.parquet/extra",
            "part-0.parquet",
            "day=2026-11-12/part-0.parquet",
            "file_date2026-11-12/part-0.parquet",
            "file_date=2026-02-30/part-0.parquet",
            "file_date=yesterday/part-0.parquet",
        ],
    )
    def test_a_path_that_does_not_follow_it_holds_no_values(self, path: str) -> None:
        assert Hive(file_date=pa.date32()).match(path) is None

    def test_reads_values_as_their_types(self) -> None:
        layout = Hive(n=pa.int64(), ok=pa.bool_())

        assert layout.match("n=7/ok=true/f.csv") == {"n": 7, "ok": True}

    def test_lists_only_the_folders_its_leading_values_name(self) -> None:
        layout = Hive(file_date=pa.date32(), region=pa.string())

        assert layout.prefix({"file_date": DAY}) == "file_date=2026-11-12/"
        assert layout.prefix({"file_date": DAY, "region": "eu"}) == (
            "file_date=2026-11-12/region=eu/"
        )
        assert layout.prefix({"region": "eu"}) == ""
        assert layout.name({"file_date": DAY}) is None

    def test_refuses_no_columns_or_types_names_cannot_hold(self) -> None:
        with pytest.raises(TypeError, match="needs its columns"):
            Hive()
        with pytest.raises(TypeError, match="not a pyarrow type"):
            Hive(day="date")  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="cannot be read as"):
            Hive(items=pa.list_(pa.int64()))

    def test_is_written_as_declared(self) -> None:
        assert repr(Hive(file_date=pa.date32())) == "Hive(file_date=date32[day])"


class TestNames:
    def test_reads_a_date_in_a_file_name(self) -> None:
        layout = Names("prices_{file_date:%Y%m%d}.csv")

        assert dict(layout.columns) == {"file_date": pa.date32()}
        assert layout.match("prices_20261112.csv") == {"file_date": DAY}

    @pytest.mark.parametrize(
        "path",
        [
            "prices_20261340.csv",
            "prices_2026111.csv",
            "prices_20261112.csv.tmp",
            "sub/prices_20261112.csv",
            "prices_20261112xcsv",
        ],
    )
    def test_a_name_that_does_not_follow_it_holds_no_values(self, path: str) -> None:
        assert Names("prices_{file_date:%Y%m%d}.csv").match(path) is None

    def test_reads_times_text_and_any_text(self) -> None:
        layout = Names("{desk}/{at:%Y-%m-%d_%H%M}_*.csv")

        assert dict(layout.columns) == {"desk": pa.string(), "at": pa.timestamp("s")}
        assert layout.match("rates/2026-11-12_0600_v2.csv") == {
            "desk": "rates",
            "at": datetime(2026, 11, 12, 6, 0),
        }

    def test_names_the_file_its_values_name_in_full(self) -> None:
        layout = Names("prices_{file_date:%Y%m%d}.csv")

        assert layout.name({"file_date": DAY}) == "prices_20261112.csv"
        assert layout.prefix({"file_date": DAY}) == ""
        assert Names("p_{d:%Y%m%d}_*.csv").name({"d": DAY}) is None

    def test_lists_only_the_folders_its_values_name(self) -> None:
        layout = Names("{file_date:%Y-%m-%d}/{desk}/positions.csv")

        assert layout.prefix({"file_date": DAY}) == "2026-11-12/"
        assert layout.prefix({"file_date": DAY, "desk": "fx"}) == "2026-11-12/fx/"
        assert layout.prefix({"desk": "fx"}) == ""

    @pytest.mark.parametrize(
        ("pattern", "message"),
        [
            ("prices.csv", "at least one field"),
            ("{d:%Y}{d:%m}", "appears twice"),
            ("{d:%y%m%d}.csv", "d:"),
            ("{d:%Y%m%d}}.csv", "braces that are not a field"),
        ],
    )
    def test_refuses_a_pattern_it_cannot_read(self, pattern: str, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            Names(pattern)

    def test_is_written_as_declared(self) -> None:
        assert repr(Names("p_{d:%Y%m%d}.csv")) == "Names('p_{d:%Y%m%d}.csv')"
