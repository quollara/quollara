import hashlib
import os
from datetime import UTC, date, datetime, tzinfo
from itertools import count
from pathlib import Path
from typing import Self

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from support.archives import GZIPPED_CSV, GzipCsv, archive_bytes
from support.s3 import LocalS3

import quollara as qa
from quollara.core.errors import DatasetNotFoundError, ErrorType, SourceError
from quollara.core.result import FingerprintCovers, SourceFile
from quollara.formats import Csv
from quollara.layouts import Hive, Names
from quollara.runtimes.polars import PolarsRuntime
from quollara.sources import Folder
from quollara.sources import folder as folder_module

DAY = date(2026, 11, 12)
WRITTEN = datetime(2026, 11, 12, 5, 41, 9, tzinfo=UTC)
HIVE = Hive(file_date=pa.date32())


class TickingClock(datetime):
    """A clock that moves on a microsecond each time it is read."""

    ticks = count()

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> Self:
        """Returns a time one microsecond after the one it last returned."""
        return cls(2026, 11, 12, 5, 41, 9, next(cls.ticks), tzinfo=UTC)


def parquet(path: Path, table: pa.Table) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path)
    os.utime(path, (WRITTEN.timestamp(), WRITTEN.timestamp()))
    return path


def holdings(root: Path, day: str = "2026-11-12", rows: int = 2) -> Path:
    table = pa.table({"account_id": [f"A{i}" for i in range(rows)], "q": [1] * rows})
    return parquet(root / f"file_date={day}" / "part-0.parquet", table)


class TestFolder:
    def test_reads_every_file_with_the_layouts_values_as_columns(
        self, tmp_path: Path
    ) -> None:
        holdings(tmp_path, "2026-11-11", rows=3)
        holdings(tmp_path, "2026-11-12", rows=2)

        snapshot = Folder(tmp_path, format="parquet", layout=HIVE).snapshot()

        assert snapshot.table.column_names == ["account_id", "q", "file_date"]
        assert snapshot.table.column("file_date").to_pylist() == (
            [date(2026, 11, 11)] * 3 + [DAY] * 2
        )
        assert len(snapshot.info.files) == 2
        assert "files" not in snapshot.info.details
        assert snapshot.info.modified_at == WRITTEN
        assert snapshot.info.fingerprint_covers is FingerprintCovers.FILES

    def test_the_data_time_is_the_moment_the_read_completed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        holdings(tmp_path)
        monkeypatch.setattr(folder_module, "datetime", TickingClock)

        info = Folder(tmp_path, format="parquet", layout=HIVE).snapshot().info

        assert info.taken_at is not None
        assert info.data_as_of == info.taken_at

    def test_fingerprints_the_content_of_the_files_sorted_without_names(
        self, tmp_path: Path
    ) -> None:
        digests = sorted(
            hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (
                holdings(tmp_path, "2026-11-12", rows=2),
                holdings(tmp_path, "2026-11-13", rows=3),
            )
        )
        expected = "".join(f"{digest}\n" for digest in digests)

        info = Folder(tmp_path, format="parquet", layout=HIVE).snapshot().info

        assert info.fingerprint == hashlib.sha256(expected.encode()).hexdigest()

    @pytest.mark.parametrize(
        ("suffix", "format", "content"),
        [(".csv", Csv(), b"id\n1\n2\n"), (".csv.gz", GzipCsv(), GZIPPED_CSV)],
        ids=["csv", "gzip"],
    )
    def test_the_same_files_sent_again_under_other_names_have_one_fingerprint(
        self, tmp_path: Path, suffix: str, format: Csv | GzipCsv, content: bytes
    ) -> None:
        for name in ("sales_20261112", "sales_20261113"):
            (tmp_path / f"{name}{suffix}").write_bytes(content)
        layout = Names(f"sales_{{day:%Y%m%d}}{suffix}")
        folder = Folder(tmp_path, format=format, layout=layout)

        fingerprints = {
            folder.partition({"day": day}).snapshot().info.fingerprint  # type: ignore[attr-defined]
            for day in (DAY, date(2026, 11, 13))
        }

        assert fingerprints == {
            hashlib.sha256(
                f"{hashlib.sha256(content).hexdigest()}\n".encode()
            ).hexdigest()
        }

    def test_archives_are_fingerprinted_by_the_members_read(
        self, tmp_path: Path
    ) -> None:
        csv = b"id\n1\n2\n"
        packed = (datetime(2026, 11, 30, 5, 9), datetime(2026, 12, 1, 5, 11))
        for name, at in zip(("sales_20261112", "sales_20261113"), packed, strict=True):
            body = archive_bytes({"sales.csv": csv}, at)
            (tmp_path / f"{name}.zip").write_bytes(body)
        folder = Folder(tmp_path, format="csv", layout=Names("sales_{day:%Y%m%d}.zip"))

        infos = [
            folder.partition({"day": day}).snapshot().info  # type: ignore[attr-defined]
            for day in (DAY, date(2026, 11, 13))
        ]

        assert infos[0].files[0].sha256 != infos[1].files[0].sha256
        assert {info.fingerprint for info in infos} == {
            hashlib.sha256(f"{hashlib.sha256(csv).hexdigest()}\n".encode()).hexdigest()
        }

    @pytest.mark.parametrize(
        "change",
        ["a file changed", "a file added", "a file sent twice"],
    )
    def test_other_content_has_another_fingerprint(
        self, tmp_path: Path, change: str
    ) -> None:
        holdings(tmp_path / "before", rows=2)
        after = tmp_path / "after"
        first = holdings(after, rows=2)
        if change == "a file changed":
            holdings(after, rows=3)
        elif change == "a file added":
            holdings(after, "2026-11-13", rows=3)
        else:
            (first.parent / "part-1.parquet").write_bytes(first.read_bytes())

        fingerprints = {
            Folder(root, format="parquet", layout=HIVE).snapshot().info.fingerprint
            for root in (tmp_path / "before", after)
        }

        assert len(fingerprints) == 2

    def test_lists_each_file_read_with_its_own_digest(self, tmp_path: Path) -> None:
        first = holdings(tmp_path)
        second = holdings(tmp_path, "2026-11-13")

        info = Folder(tmp_path, format="parquet", layout=HIVE).snapshot().info

        assert [(f.location, f.size, f.sha256) for f in info.files] == [
            (
                str(path),
                path.stat().st_size,
                hashlib.sha256(path.read_bytes()).hexdigest(),
            )
            for path in (first, second)
        ]
        assert all(f.modified_at is not None for f in info.files)

    def test_never_reads_hidden_or_unmatched_files(self, tmp_path: Path) -> None:
        holdings(tmp_path)
        day = tmp_path / "file_date=2026-11-12"
        (day / "_SUCCESS").write_text("")
        (day / ".part-0.parquet.crc").write_text("")
        (tmp_path / "README.txt").write_text("not a delivery")

        looked = Folder(tmp_path, format="parquet", layout=HIVE).look()

        assert [found.location for found in looked.found] == [
            f"{tmp_path}/file_date=2026-11-12/part-0.parquet"
        ]

    def test_without_a_layout_reads_the_files_directly_in_it(
        self, tmp_path: Path
    ) -> None:
        parquet(tmp_path / "a.parquet", pa.table({"n": [1]}))
        parquet(tmp_path / "deeper" / "b.parquet", pa.table({"n": [2]}))
        (tmp_path / "notes.txt").write_text("x")

        folder = Folder(tmp_path, format="parquet", files="*.parquet")

        assert folder.snapshot().table.to_pylist() == [{"n": 1}]
        assert folder.partition_columns == {}

    def test_files_that_differ_in_their_columns_cannot_be_read_together(
        self, tmp_path: Path
    ) -> None:
        holdings(tmp_path)
        parquet(
            tmp_path / "file_date=2026-11-12" / "part-1.parquet",
            pa.table({"account_id": ["X"], "q": ["1"]}),
        )

        with pytest.raises(SourceError) as failure:
            Folder(tmp_path, format="parquet", layout=HIVE).snapshot()

        assert failure.value.error_type is ErrorType.INVALID_DATA
        assert str(failure.value) == (
            "file_date=2026-11-12/part-1.parquet does not have the columns of "
            "file_date=2026-11-12/part-0.parquet: q string, not int64"
        )

    def test_a_file_with_a_column_the_layout_names_is_refused(
        self, tmp_path: Path
    ) -> None:
        parquet(
            tmp_path / "file_date=2026-11-12" / "p.parquet",
            pa.table({"file_date": ["x"]}),
        )

        with pytest.raises(SourceError, match="which the layout also names"):
            Folder(tmp_path, format="parquet", layout=HIVE).snapshot()

    def test_a_folder_not_there_or_empty_is_told_apart(self, tmp_path: Path) -> None:
        (tmp_path / "empty").mkdir()

        missing = Folder(tmp_path / "nope", format="csv")
        empty = Folder(tmp_path / "empty", format="csv", files="*.csv")

        assert missing.look().missing == f"no folder {tmp_path}/nope/"
        assert empty.look().missing == f"no files matching *.csv in {tmp_path}/empty/"
        with pytest.raises(DatasetNotFoundError, match="no folder"):
            missing.snapshot()

    def test_a_folder_that_changes_while_read_fails_the_read(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        holdings(tmp_path)
        folder = Folder(tmp_path, format="parquet", layout=HIVE)
        original = Folder._list
        calls = []

        def listing(self: Folder, values: object) -> object:
            calls.append(values)
            if len(calls) == 2:
                holdings(tmp_path, "2026-11-13")
            return original(self, values)  # type: ignore[arg-type]

        monkeypatch.setattr(Folder, "_list", listing)

        with pytest.raises(SourceError) as failure:
            folder.snapshot()

        assert failure.value.error_type is ErrorType.UNAVAILABLE
        assert "changed while it was read" in str(failure.value)

    def test_reads_csv_files_with_one_reader(self, tmp_path: Path) -> None:
        (tmp_path / "prices_20261112.csv").write_text("isin;price\nXS1;1.5\n")
        folder = Folder(
            tmp_path,
            format=Csv(delimiter=";", schema={"price": pa.float64()}),
            layout=Names("prices_{file_date:%Y%m%d}.csv"),
        )

        snapshot = folder.partition({"file_date": DAY}).snapshot()  # type: ignore[attr-defined]

        assert snapshot.table.column_names == ["isin", "price", "file_date"]
        assert snapshot.declared["price"].type == pa.float64()

    def test_a_part_named_by_its_files_lists_only_its_file_with_its_digest(
        self, tmp_path: Path
    ) -> None:
        wanted = tmp_path / "prices_20261112.csv"
        wanted.write_text("isin;price\nXS1;1.5\n")
        (tmp_path / "prices_20261113.csv").write_text("isin;price\nXS2;2.5\n")
        folder = Folder(
            tmp_path,
            format=Csv(delimiter=";"),
            layout=Names("prices_{file_date:%Y%m%d}.csv"),
        )

        part = folder.partition({"file_date": DAY})
        info = part.snapshot().info  # type: ignore[attr-defined]

        assert [(f.location, f.sha256) for f in info.files] == [
            (str(wanted), hashlib.sha256(wanted.read_bytes()).hexdigest())
        ]

    def test_a_part_is_only_the_files_for_its_values(self, tmp_path: Path) -> None:
        holdings(tmp_path, "2026-11-11", rows=3)
        written = holdings(tmp_path, "2026-11-12", rows=2)
        folder = Folder(tmp_path, format="parquet", layout=HIVE)

        part = folder.partition({"file_date": DAY})

        assert part.name == folder.name
        assert part.snapshot().table.num_rows == 2  # type: ignore[attr-defined]
        assert part.look().found == (  # type: ignore[attr-defined]
            SourceFile(str(written), written.stat().st_size, WRITTEN),
        )
        with pytest.raises(ValueError, match="no column day"):
            folder.partition({"day": DAY})

    @pytest.mark.parametrize(
        ("kwargs", "error", "message"),
        [
            (
                {"location": "https://example.org/x/"},
                ValueError,
                "is local, or in a store",
            ),
            ({"layout": "hive"}, TypeError, "layout from qa.layouts"),
            ({"files": ""}, TypeError, "name pattern"),
        ],
    )
    def test_refuses_what_it_cannot_read(
        self, tmp_path: Path, kwargs: dict[str, object], error: type, message: str
    ) -> None:
        given = {"location": tmp_path, "format": "parquet", **kwargs}

        with pytest.raises(error, match=message):
            Folder(**given)  # type: ignore[arg-type]

    def test_is_named_for_its_folder_and_says_what_it_holds(
        self, tmp_path: Path
    ) -> None:
        folder = Folder(tmp_path / "holdings", format="parquet", layout=HIVE)

        assert folder.name == "holdings"
        assert folder.delivery_kind == "folder"
        assert repr(folder) == (
            f"Folder('{tmp_path}/holdings/', format=Parquet(), "
            "layout=Hive(file_date=date32[day]))"
        )


@pytest.mark.s3
class TestStoredFolder:
    def test_reads_a_partition_in_s3(self, s3: LocalS3) -> None:
        bucket = s3.new_bucket()
        sink = pa.BufferOutputStream()
        pq.write_table(pa.table({"account_id": ["A1"]}), sink)
        with s3.filesystem.open_output_stream(
            f"{bucket}/raw/holdings/file_date=2026-11-12/part-0.parquet"
        ) as stream:
            stream.write(sink.getvalue().to_pybytes())
        folder = Folder(f"s3://{bucket}/raw/holdings/", format="parquet", layout=HIVE)

        there = qa.run(
            qa.Suite(
                "holdings",
                dataset=folder,
                delivery=qa.Delivery(
                    availability=qa.delivery.FilePartition(file_date=DAY)
                ),
                checks=[qa.rules.NotNull("account_id")],
            ),
            runtime=PolarsRuntime(),
        )
        missing = qa.run(
            qa.Suite(
                "holdings",
                dataset=folder,
                delivery=qa.Delivery(
                    availability=qa.delivery.FilePartition(file_date=date(2026, 11, 13))
                ),
                checks=[qa.rules.NotNull("account_id")],
            ),
            runtime=PolarsRuntime(),
        )

        assert there.status is qa.Status.PASSED
        assert there.delivery is not None
        assert there.source is not None
        assert there.source.files[0].sha256 is not None
        assert there.source.files[0].location == (
            f"s3://{bucket}/raw/holdings/file_date=2026-11-12/part-0.parquet"
        )
        assert missing.delivery is not None
        assert missing.delivery.availability.message == (
            f"no folder s3://{bucket}/raw/holdings/file_date=2026-11-13/"
        )

    def test_a_password_in_the_location_is_never_shown_or_recorded(
        self, s3: LocalS3
    ) -> None:
        bucket = s3.new_bucket()
        folder = Folder(f"s3://reader:secret@{bucket}/raw/", format="parquet")

        result = qa.run(
            qa.Suite("raw", dataset=folder, checks=[qa.rules.NotNull("x")]),
            runtime=PolarsRuntime(),
        )

        assert repr(folder) == (
            f"Folder('s3://reader:***@{bucket}/raw/', format=Parquet())"
        )
        assert "secret" not in qa.report.to_json(result)


class TestFolderDelivery:
    def test_layout_columns_need_not_be_in_the_expected_schema(
        self, tmp_path: Path
    ) -> None:
        holdings(tmp_path)
        expected = qa.Schema([("account_id", pa.string()), ("q", pa.int64())])
        suite = qa.Suite(
            "holdings",
            dataset=Folder(tmp_path, format="parquet", layout=HIVE),
            delivery=qa.Delivery(
                availability=qa.delivery.FilePartition(file_date=DAY),
                expected_schema=expected,
            ),
            checks=[qa.rules.NotNull("account_id")],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.status is qa.Status.PASSED
        assert result.slice == {"file_date": DAY}

    def test_a_file_that_differs_makes_the_delivery_unreadable(
        self, tmp_path: Path
    ) -> None:
        holdings(tmp_path)
        parquet(
            tmp_path / "file_date=2026-11-12" / "part-1.parquet",
            pa.table({"account_id": ["X"]}),
        )
        suite = qa.Suite(
            "holdings",
            dataset=Folder(tmp_path, format="parquet", layout=HIVE),
            delivery=qa.Delivery(availability=qa.delivery.FilePartition(file_date=DAY)),
            checks=[],
        )

        result = qa.run(suite, runtime=PolarsRuntime())

        assert result.delivery is not None
        assert result.delivery.readable.message == (
            "file_date=2026-11-12/part-1.parquet does not have the columns of "
            "file_date=2026-11-12/part-0.parquet: no q"
        )
        # Found, but not read: listed without digests.
        assert result.source is not None
        assert [f.sha256 for f in result.source.files] == [None, None]

    def test_old_data_zipped_again_has_the_data_version_it_had(
        self, tmp_path: Path
    ) -> None:
        csv = b"id\n1\n2\n"
        layout = Names("sales_{day:%Y%m%d}.zip")
        days = (DAY, date(2026, 11, 13))
        packed = (datetime(2026, 11, 30, 5, 9), datetime(2026, 12, 1, 5, 11))
        for name, at in zip(("sales_20261112", "sales_20261113"), packed, strict=True):
            body = archive_bytes({"sales.csv": csv}, at)
            (tmp_path / f"{name}.zip").write_bytes(body)

        def delivered(day: date) -> qa.DeliveryResult:
            suite = qa.Suite(
                "sales",
                dataset=Folder(tmp_path, format="csv", layout=layout),
                delivery=qa.Delivery(availability=qa.delivery.FilePartition(day=day)),
                checks=[],
            )
            result = qa.run(suite, runtime=PolarsRuntime())
            assert result.delivery is not None
            return result.delivery

        versions = [delivered(day).data_version for day in days]
        content = hashlib.sha256(csv).hexdigest()

        assert (
            versions
            == ["sha256:" + hashlib.sha256(f"{content}\n".encode()).hexdigest()] * 2
        )
