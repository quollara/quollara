# Folders

`Folder` combines matching files with one format into one table. Polars reads
the selected members before the row checks. Use a folder to check a batch
together while retaining the origin and digest of each file.

## Flat files

Select the basenames that belong to the batch.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

from pathlib import Path
from datetime import date

root = Path("daily")
root.mkdir()
for day in ("20261111", "20261112"):
    (root / f"trips_{day}.csv").write_text(
        "passenger_count\n1\n",
        encoding="utf-8",
    )

flat = qa.sources.Folder(root, format="csv", files="trips_*.csv")
print(f"Rows:  {flat.snapshot().table.num_rows}")
```

```text
Rows:  2
```

## Hive layouts

Derive typed partition columns from directory names.

```python
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

import quollara as qa

for day, passengers in (
    ("2026-11-11", [1, 2, 1]),
    ("2026-11-12", [3, 1]),
):
    folder = Path(f"trips/file_date={day}")
    folder.mkdir(parents=True)
    pq.write_table(
        pa.table({
            "passenger_count": passengers,
            "fare_amount": [12.5] * len(passengers),
        }),
        folder / "part-0.parquet",
    )

trips = qa.sources.Folder(
    "trips",
    format=qa.formats.Parquet(),
    layout=qa.layouts.Hive(file_date=pa.date32()),
)
snapshot = trips.snapshot()
print(f"Columns:             {', '.join(snapshot.table.column_names)}")
print(f"Rows:                {snapshot.table.num_rows}")
print(f"Files:               {len(snapshot.info.files)}")
print(f"Fingerprint covers:  {snapshot.info.fingerprint_covers}")
```

```text
Columns:             passenger_count, fare_amount, file_date
Rows:                5
Files:               2
Fingerprint covers:  files
```

## Filename layouts

Select one dated file as a delivery.

```python
daily = qa.sources.Folder(
    root,
    format="csv",
    layout=qa.layouts.Names("trips_{file_date:%Y%m%d}.csv"),
)
suite = qa.Suite(
    "daily_trips",
    dataset=daily,
    checks=[qa.rules.NotNull("passenger_count")],
    delivery=qa.Delivery(
        availability=qa.delivery.FilePartition(file_date=date(2026, 11, 12))
    ),
)
result = qa.run(suite, runtime=PolarsRuntime())
print(f"Rows:       {result.row_count}")
print(f"File read:  {Path(result.source.files[0].location).name}")
```

```text
Rows:       1
File read:  trips_20261112.csv
```

A `Names` layout can include directories, text fields and fixed-width dates.
Layout columns follow the file columns. A name collision or a difference in
file column names, order or types stops the read.

Without a layout, `Folder` reads direct children. It ignores names starting
with a dot or underscore. A partition narrows the directory prefix where
possible. A date embedded in a basename can require listing the entire
directory. Only matching files are copied.

`Folder` lists again after copying and compares membership, size and
modification time. A stable listing can still be incomplete from the producer's
perspective. The folder fingerprint combines the digests of the data read from
its files, without their names. The same files sent again under other names
have the same fingerprint.
Use a delivery requirement for the expected volume. See [S3](s3.md), [Google
Cloud Storage](gcs.md) or [SFTP](sftp.md) for remote folders.
