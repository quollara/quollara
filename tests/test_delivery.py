from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta, timezone
from functools import partial

import pyarrow as pa
import pytest

from quollara.core import ir
from quollara.core.dataset import Dataset
from quollara.core.delivery import Availability, Finding, Looked
from quollara.core.errors import ErrorType, SourceError, SuiteDefinitionError
from quollara.core.result import Scalar, SourceFile
from quollara.delivery import (
    File,
    FileChangedSince,
    FilePartition,
    Folder,
    Table,
    TablePartition,
)

SINCE = datetime(2026, 11, 12, 6, 0, tzinfo=UTC)
DAY = date(2026, 11, 12)


def looked(*modified: datetime | None) -> Looked:
    return Looked(
        "/landing/securities.csv", tuple(SourceFile("/x", 1, m) for m in modified)
    )


class FakeFolder:
    name = "holdings"
    delivery_kind = "folder"

    def __init__(self) -> None:
        self.asked: list[Mapping[str, Scalar]] = []

    @property
    def partition_columns(self) -> Mapping[str, pa.DataType]:
        return {"file_date": pa.date32()}

    def partition(self, values: Mapping[str, Scalar]) -> Dataset:
        self.asked.append(values)
        return self


class FakeTable:
    name = "trades"
    delivery_kind = "table"


def assert_named_by_values(adapter: Callable[..., Availability]) -> None:
    """Values name the delivery, and are refused when a column cannot hold them."""
    named = adapter(month=DAY, desk="rates")

    assert named.parameters() == {"desk": "rates", "month": DAY}
    assert list(named.parameters()) == ["desk", "month"]
    assert named == adapter(desk="rates", month=DAY)
    assert named != adapter(desk="rates", month=DAY + timedelta(days=1))
    assert hash(named) == hash(adapter(desk="rates", month=DAY))
    assert repr(named).endswith("desk='rates', month=datetime.date(2026, 11, 12))")
    with pytest.raises(TypeError, match="month: a delivery's value must not be None"):
        adapter(month=None)
    with pytest.raises(TypeError, match="month: list is not a value a column"):
        adapter(month=[1])


class TestFile:
    def test_is_there_when_the_file_is(self) -> None:
        assert File().judge(looked(SINCE)) is None
        assert File().judge(
            Looked("/a", missing="no file /a", reason="file_missing")
        ) == Finding("file_missing", "no file /a")

    def test_applies_to_a_file_only(self) -> None:
        with pytest.raises(SuiteDefinitionError, match="applies to a file"):
            File().check(FakeTable())

    def test_says_what_it_expects(self) -> None:
        assert File().statement("prices.csv") == "prices.csv is there"
        assert (File().kind, File().version) == ("file", "1")

    def test_its_values_name_the_delivery(self) -> None:
        assert_named_by_values(File)

    def test_without_values_the_delivery_has_no_name(self) -> None:
        assert File().parameters() == {}
        assert repr(File()) == "File()"
        assert File() == File()


class TestFileChangedSince:
    @pytest.mark.parametrize(
        ("modified", "reason"),
        [
            (SINCE, None),
            (SINCE + timedelta(seconds=1), None),
            (
                SINCE - timedelta(seconds=1),
                "last written 2026-11-12T05:59:59+00:00, before "
                "2026-11-12T06:00:00+00:00",
            ),
        ],
    )
    def test_is_there_when_written_at_or_after_the_time(
        self, modified: datetime, reason: str | None
    ) -> None:
        finding = FileChangedSince(SINCE).judge(looked(modified))

        assert (finding and finding.message) == reason

    def test_a_file_too_old_says_when_it_was_written(self) -> None:
        finding = FileChangedSince(SINCE).judge(looked(SINCE - timedelta(seconds=1)))

        assert finding is not None
        assert finding.reason == "file_too_old"
        assert dict(finding.details) == {
            "modified_at": "2026-11-12T05:59:59+00:00",
            "since": "2026-11-12T06:00:00+00:00",
        }

    def test_compares_instants_across_time_zones(self) -> None:
        london_winter = timezone(timedelta(hours=0))
        tokyo = timezone(timedelta(hours=9))
        since = datetime(2026, 11, 12, 15, 0, tzinfo=tokyo)  # 06:00 UTC

        assert (
            FileChangedSince(since).judge(
                looked(datetime(2026, 11, 12, 6, 0, tzinfo=london_winter))
            )
            is None
        )

    def test_not_there_is_not_there(self) -> None:
        assert FileChangedSince(SINCE).judge(
            Looked("/a", missing="no file /a", reason="file_missing")
        ) == Finding("file_missing", "no file /a")

    def test_cannot_decide_without_the_time_the_file_was_written(self) -> None:
        with pytest.raises(SourceError) as refused:
            FileChangedSince(SINCE).judge(looked(None))

        assert refused.value.error_type is ErrorType.NOT_SUPPORTED
        assert "does not say when it was last written" in str(refused.value)

    def test_needs_an_aware_time(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            FileChangedSince(datetime(2026, 11, 12, 6, 0))
        with pytest.raises(TypeError, match="must be a datetime"):
            FileChangedSince(DAY)  # type: ignore[arg-type]

    def test_says_the_time_but_is_named_only_by_its_values(self) -> None:
        adapter = FileChangedSince(SINCE)

        assert adapter.parameters() == {}
        assert adapter.statement("securities.csv") == (
            "securities.csv was last written at or after 2026-11-12T06:00:00+00:00"
        )
        assert adapter == FileChangedSince(SINCE)
        assert adapter != FileChangedSince(SINCE + timedelta(hours=1))
        assert repr(adapter) == f"FileChangedSince({SINCE!r})"

    def test_its_values_name_the_delivery(self) -> None:
        assert_named_by_values(partial(FileChangedSince, SINCE))
        assert FileChangedSince(SINCE, month=DAY) != FileChangedSince(
            SINCE + timedelta(hours=1), month=DAY
        )


class TestFolder:
    def test_applies_to_a_folder_only(self) -> None:
        Folder().check(FakeFolder())
        with pytest.raises(SuiteDefinitionError, match="applies to a folder of files"):
            Folder().check(FakeTable())

    def test_says_what_it_expects(self) -> None:
        assert Folder().statement("holdings") == "holdings has files"

    def test_its_values_name_the_delivery(self) -> None:
        assert_named_by_values(Folder)


class TestFilePartition:
    def test_reads_only_the_part_named_for_its_values(self) -> None:
        folder = FakeFolder()
        adapter = FilePartition(file_date=DAY)

        adapter.source(folder)

        assert folder.asked == [{"file_date": DAY}]
        assert ir.slice_of(adapter.selection()) == {"file_date": DAY}

    def test_refuses_values_the_layout_does_not_have(self) -> None:
        with pytest.raises(SuiteDefinitionError) as refused:
            FilePartition(day=DAY).check(FakeFolder())

        assert str(refused.value) == (
            "delivery: FilePartition names day, which the layout of 'holdings' "
            "does not have; its columns: file_date"
        )

    def test_refuses_a_value_of_another_type(self) -> None:
        with pytest.raises(
            SuiteDefinitionError, match="not a value of file_date's type"
        ):
            FilePartition(file_date="yesterday").check(FakeFolder())

    def test_refuses_a_table(self) -> None:
        with pytest.raises(SuiteDefinitionError, match="'trades' is a table"):
            FilePartition(file_date=DAY).check(FakeTable())

    def test_says_what_it_expects(self) -> None:
        assert FilePartition(file_date=DAY).statement("holdings") == (
            "holdings has files where file_date is 2026-11-12"
        )


class TestTable:
    def test_is_found_by_reading(self) -> None:
        assert Table().look(FakeTable()) is None
        assert Table().judge_rows(0) is None

    def test_says_what_it_expects(self) -> None:
        assert Table().statement("trades") == "trades is there"

    def test_its_values_name_the_delivery_without_choosing_rows(self) -> None:
        assert_named_by_values(Table)
        assert Table(month=DAY).selection() is None
        assert Table.whole_source


class TestTablePartition:
    def test_is_there_when_a_row_has_its_values(self) -> None:
        adapter = TablePartition(file_date=DAY, desk="rates")

        assert adapter.judge_rows(1) is None
        assert adapter.judge_rows(0) == Finding(
            "rows_missing", "no rows where desk is 'rates' and file_date is 2026-11-12"
        )

    def test_selects_its_rows(self) -> None:
        assert ir.slice_of(TablePartition(file_date=DAY).selection()) == {
            "file_date": DAY
        }

    def test_needs_values(self) -> None:
        with pytest.raises(TypeError, match=r"TablePartition\(file_date=run_date\)"):
            TablePartition()

    def test_equal_for_equal_values(self) -> None:
        assert TablePartition(a=1, b=2) == TablePartition(b=2, a=1)
        assert TablePartition(a=1) != FilePartition(a=1)
        assert hash(TablePartition(a=1)) == hash(TablePartition(a=1))
        assert repr(TablePartition(b=2, a=1)) == "TablePartition(a=1, b=2)"

    def test_its_values_name_the_delivery(self) -> None:
        assert_named_by_values(TablePartition)

    def test_is_part_of_its_table(self) -> None:
        assert not TablePartition.whole_source
        assert FilePartition.whole_source
