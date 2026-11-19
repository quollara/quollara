# Folders of files

`qa.sources.Folder` reads the files in a folder as one table, with one
format. The folder can be local, or in object storage at an `s3://` or
`gs://` URI, reached as [files](files.md#files-in-object-storage) are.

```python
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

import quollara as qa

for day, accounts in (("2026-11-11", ["A1", "A2", "A3"]), ("2026-11-12", ["A1", "A2"])):
    folder = Path(f"holdings/file_date={day}")
    folder.mkdir(parents=True)
    pq.write_table(
        pa.table({"account_id": accounts, "quantity": [100] * len(accounts)}),
        folder / "part-0.parquet",
    )

holdings = qa.sources.Folder(
    "holdings",
    format=qa.formats.Parquet(),
    layout=qa.layouts.Hive(file_date=pa.date32()),
)
snapshot = holdings.snapshot()
print(snapshot.table.column_names, snapshot.table.num_rows)
print(snapshot.info.details["files"], snapshot.info.fingerprint_covers)
```

```text
['account_id', 'quantity', 'file_date'] 5
2 files
```

## Layouts

A layout says how file and folder names hold column values, and those values
become columns of the files' rows, after the files' own columns.

`qa.layouts.Hive(file_date=pa.date32())` reads folders named
`file_date=2026-11-12`, one level per column, in the order given, with the
files inside. A value is read as its column's type by the same rules as a
CSV value.

`qa.layouts.Names("prices_{file_date:%Y%m%d}.csv")` reads values written in
names. A field `{name:format}` is a date, or a date and time, in a
fixed-width format, as [`DateFormat`](../rules/date-format.md) reads one,
and its column is a date, or a timestamp when the format has a time. A field
`{name}` is text, up to the next `/`, and `*` stands for any text within a
name. A pattern can name folders too, as in
`"{file_date:%Y-%m-%d}/positions.csv"`.

Without a layout, the folder's files are those directly in it. `files=`
limits them by name, as in `files="*.parquet"`. Names starting with `.` or
`_`, such as `_SUCCESS`, are never files of the folder.

## One delivery at a time

With a [delivery](../delivery.md#a-folder-for-each-day),
`qa.delivery.FilePartition(file_date=run_date)` lists only the folder or
files that the layout names for those values, and reads only them.

## What a run reads and records

Each run lists the files, copies and checks each one as a file source does,
reads them, and lists the folder again. A folder that changed while it was
read fails the read, so a run never checks half of a delivery. Every file
must have the same columns, of the same types; a file that differs fails the
read, naming the file and the difference.

The record holds the folder, the number of files, the newest file's
modification time, and one SHA-256 that covers the files read, by name and
content. Folders run on the Polars runtime, in your process. For a large
lake, read it with Spark and check the DataFrame with
[`SparkDataFrame`](spark.md).
