# Google Cloud Storage

The Google Cloud Storage store resolves `gs://` and `gcs://` bucket locations.
`File` copies one object. `Folder` lists and copies a group before Polars
checks the rows. A supplier can deliver to the location your job already reads.

## Access

Use Application Default Credentials from the workload service account. On a
workstation, configure them with `gcloud auth application-default login`.

## One file

Run the check using the credentials of the worker.

<!-- skip: requires access to the Google Cloud Storage service -->
```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

source = qa.sources.File("gs://landing/monthly/holdings_2026-11.parquet")
check = qa.rules.NotNull("account_id")
result = qa.run(
    qa.Suite("monthly_holdings", dataset=source, checks=[check]),
    runtime=PolarsRuntime(),
)
print(result.status)
if result.source is not None:
    for member in result.source.files:
        print(member.location, member.size, member.modified_at, member.sha256)
```

## Dated folder

Select the delivery for the scheduled date.

<!-- skip: requires access to the Google Cloud Storage service -->
```python
from datetime import date

import pyarrow as pa

folder = qa.sources.Folder(
    "gs://landing/daily/holdings/",
    format="parquet",
    layout=qa.layouts.Hive(file_date=pa.date32()),
)
delivery = qa.Delivery(
    availability=qa.delivery.FilePartition(file_date=date(2026, 11, 12))
)
result = qa.run(
    qa.Suite(
        "daily_holdings",
        dataset=folder,
        delivery=delivery,
        checks=[check],
    ),
    runtime=PolarsRuntime(),
)
print(result.status)
if result.source is not None:
    for member in result.source.files:
        print(member.location, member.size, member.modified_at, member.sha256)
```

## Configured filesystem

Pass a configured filesystem to the source that needs it.

<!-- skip: requires access to the Google Cloud Storage service -->
```python
import pyarrow.fs as pafs

filesystem = pafs.GcsFileSystem()
source = qa.sources.File(
    "gs://landing/monthly/holdings_2026-11.parquet",
    filesystem=filesystem,
)
```

## Source evidence

Inspect `result.source.files` after a completed read for each URI, size,
reported modification time when available and SHA-256. A `File` fingerprint
covers the data it read: its bytes, or the selected archive member's. A
`Folder` fingerprint covers the data of its files, without their names. Put
credentials in the platform configuration and use credential-free paths. A
password written in a location shows as `***` in descriptions, messages and
records.

An explicit missing-file finding fails the delivery. A connection or permission
error can prevent the run from deciding availability. See [Folders](folders.md)
for layouts and [Add a storage service](storage-services.md) to read from
another service.
