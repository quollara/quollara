# Google Cloud Storage

<!-- live -->
<!-- service: gcs -->

`File` and `Folder` read `gs://` and `gcs://` locations from Google Cloud
Storage. A run copies the objects it reads, checks the copy, and records the
SHA-256 of each object. A producer can deliver to the bucket your pipeline
already reads, and the record shows exactly which bytes the run checked.

## Connect to Google Cloud Storage

Quollara reads Google Cloud Storage with Arrow's client. The client needs
credentials that can read the bucket.

| Setting | What it is | From the environment | `GcsFileSystem` parameter |
| --- | --- | --- | --- |
| Bucket and path | Where the objects are. | The location: `gs://bucket/path` | The location |
| Credentials | The identity that reads the bucket. It needs the role Storage Object Viewer on the bucket. | Application Default Credentials: the key file that `GOOGLE_APPLICATION_CREDENTIALS` names; else the credentials of `gcloud auth application-default login`; else the service account of the machine on Google Cloud | `access_token` and `credential_token_expiration` |

You can provide the credentials in two ways: use the Application Default
Credentials of the machine, or pass an access token as parameters.

### Choose how to provide the credentials

Use the Application Default Credentials when the machine has them: on Google
Cloud, with the service account of the workload, or on a workstation, after
`gcloud auth application-default login`. Pass an access token when your code
gets a short-lived token from a token service or a secret store.

### Use the Application Default Credentials

1. Sign in on a workstation. On Google Cloud, the service account of the
   workload signs in for you.

    ```bash
    gcloud auth application-default login
    ```

2. Run the suite. The source needs only the location of the object.

    ```python
    import quollara as qa
    from quollara.runtimes.polars import PolarsRuntime

    holdings = qa.sources.File(
        "gs://quollara-docs-landing/monthly/holdings_2026-11.parquet"
    )
    suite = qa.Suite(
        "monthly_holdings",
        dataset=holdings,
        checks=[qa.rules.NotNull("account_id")],
    )
    result = qa.run(suite, runtime=PolarsRuntime())
    check = result.checks[0]
    print(f"Run status:  {result.status.value}")
    print(f"Check:       {check.check_id}, {check.status.value}")
    print(f"Message:     {check.message}")
    print(f"Location:    {result.source.files[0].location}")
    ```

    ```text
    Run status:  failed
    Check:       not_null:account_id, failed
    Message:     1 of 4 rows is missing account_id
    Location:    gs://quollara-docs-landing/monthly/holdings_2026-11.parquet
    ```

To use a service account's key file instead, set
`GOOGLE_APPLICATION_CREDENTIALS` to the path of the file.

### Pass an access token as parameters

1. Get a token from where your team keeps it. In this example, `read_secret`
   stands for your token service or secret store. Replace it with your own
   client.
2. Make a `pyarrow.fs.GcsFileSystem` with the token and the time it expires.
3. Pass the client to the source with `filesystem=`.

```python
import os
from datetime import datetime

import pyarrow.fs as pafs


def read_secret(name: str) -> str:
    """Returns a secret. Replace it with your token service's client."""
    return os.environ[name]


def landing_store() -> pafs.GcsFileSystem:
    """Reads the landing bucket with a token from the token service."""
    return pafs.GcsFileSystem(
        access_token=read_secret("GCS_ACCESS_TOKEN"),
        credential_token_expiration=datetime.fromisoformat(
            read_secret("GCS_TOKEN_EXPIRY")
        ),
    )


holdings = qa.sources.File(
    "gs://quollara-docs-landing/monthly/holdings_2026-11.parquet",
    filesystem=landing_store(),
)
suite = qa.Suite(
    "monthly_holdings",
    dataset=holdings,
    checks=[qa.rules.NotNull("account_id")],
)
result = qa.run(suite, runtime=PolarsRuntime())
record = qa.report.to_json(result)
print(f"Run status:       {result.status.value}")
print(f"Location:         {result.source.files[0].location}")
print(f"Token in record:  {read_secret('GCS_ACCESS_TOKEN') in record}")
```

```text
Run status:       failed
Location:         gs://quollara-docs-landing/monthly/holdings_2026-11.parquet
Token in record:  False
```

The client does not renew the token. Make a new client, with a new token,
before the token expires.

### When Google refuses the credentials

If Google refuses the credentials, `qa.run` does not raise an exception. The
run stops before the checks and records the reason.

```python
refused = pafs.GcsFileSystem(
    access_token="not-a-token",
    credential_token_expiration=datetime.fromisoformat(
        read_secret("GCS_TOKEN_EXPIRY")
    ),
)
holdings = qa.sources.File(
    "gs://quollara-docs-landing/monthly/holdings_2026-11.parquet",
    filesystem=refused,
)
suite = qa.Suite(
    "monthly_holdings",
    dataset=holdings,
    checks=[qa.rules.NotNull("account_id")],
)
result = qa.run(suite, runtime=PolarsRuntime())
print(f"Run status:    {result.status.value}")
print(f"Error:         {result.error.type.value}")
print(f"Message:       {result.error.message}")
print(f"Check status:  {result.checks[0].status.value}")
```

```text
Run status:    error
Error:         permission_denied
Message:       Could not read dataset 'holdings_2026-11.parquet': gs://quollara-docs-landing/monthly/holdings_2026-11.parquet: could not read (PermissionError). Grant access and run again. The full error is in the 'quollara' log. No check ran.
Check status:  not_run
```

Check the credentials and the identity's role on the bucket, then run the
suite again.

## Check a dated delivery

When a producer writes one folder for each day, read the folder with a
layout, and check the delivery of one day. Here the folder is named by date,
such as `file_date=2026-11-12/`.

```python
from datetime import date

import pyarrow as pa

daily = qa.sources.Folder(
    "gs://quollara-docs-landing/daily/holdings/",
    format="parquet",
    layout=qa.layouts.Hive(file_date=pa.date32()),
)
runs = {}
for day in (date(2026, 11, 12), date(2026, 11, 13)):
    suite = qa.Suite(
        "daily_holdings",
        dataset=daily,
        delivery=qa.Delivery(
            availability=qa.delivery.FilePartition(file_date=day)
        ),
        checks=[qa.rules.NotNull("account_id")],
    )
    result = qa.run(suite, runtime=PolarsRuntime())
    runs[day] = result
    step = result.delivery.availability
    print(day)
    print(f"  Availability:  {step.status.value}")
    print(f"  Reason:        {step.reason}")
    print(f"  Rows:          {result.row_count}")
```

```text
2026-11-12
  Availability:  passed
  Reason:        None
  Rows:          4
2026-11-13
  Availability:  failed
  Reason:        folder_missing
  Rows:          None
```

A day with no folder fails availability with `folder_missing`, and no check
runs. See [Deliveries](../deliveries/README.md) for the steps of a delivery,
and [Folders](folders.md) for layouts.

## What the record keeps

For each object it read, the result keeps the location, the size, the time
the store reports it was last written, and its SHA-256.

```python
for file in runs[date(2026, 11, 12)].source.files:
    print(f"File:           {file.location}")
    print(f"  Size:         {file.size} bytes")
    print(f"  Written at:   {file.modified_at.isoformat()}")
    print(f"  SHA-256:      {file.sha256}")
```

```text
File:           gs://quollara-docs-landing/daily/holdings/file_date=2026-11-12/part-0.parquet
  Size:         783 bytes
  Written at:   2026-12-07T02:32:08.290000+00:00
  SHA-256:      ee27d5b2b74bf60ebd6c8626f5bb0406175e0e5e45bdee2cf431f67eb609a39e
```

A `File` fingerprint covers the bytes it read. A `Folder` fingerprint covers
the data of its files, without their names. The record never keeps the
credentials.

To read from a storage service that is not S3, Google Cloud Storage or SFTP,
see [Add a storage service](storage-services.md).
