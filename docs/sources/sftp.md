# SFTP

The SFTP store reads files from an SSH file server. `File` copies one object.
`Folder` lists and copies a group before Polars checks the rows. A supplier can
deliver to the location your job already reads.

## Access

Install `quollara[sftp]`. Use the SSH agent or a key in `~/.ssh`. Specify the
user and optional port in the URI. Paths start at the server root. Verify the
host fingerprint with the owner before adding it to `~/.ssh/known_hosts`. An
unknown host key stops access.

## One file

Run the check using the credentials of the worker.

<!-- skip: requires access to the SFTP service -->
```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

source = qa.sources.File(
    "sftp://acme@sftp.vendor.example/prices/prices_20261112.csv"
)
check = qa.rules.NotNull("price")
result = qa.run(
    qa.Suite("prices", dataset=source, checks=[check]),
    runtime=PolarsRuntime(),
)
print(result.status, result.source.files)
```

## Dated folder

Select the delivery for the scheduled date.

<!-- skip: requires access to the SFTP service -->
```python
from datetime import date

folder = qa.sources.Folder(
    "sftp://acme@sftp.vendor.example/prices/",
    format="csv",
    layout=qa.layouts.Names("prices_{file_date:%Y%m%d}.csv"),
)
delivery = qa.Delivery(
    availability=qa.delivery.FilePartition(file_date=date(2026, 11, 12))
)
result = qa.run(
    qa.Suite(
        "daily_prices",
        dataset=folder,
        delivery=delivery,
        checks=[check],
    ),
    runtime=PolarsRuntime(),
)
print(result.status, result.source.files)
```

## Configured filesystem

Pass a configured filesystem to the source that needs it.

<!-- skip: needs an SFTP server -->
```python
import paramiko
from quollara.sources.stores import sftp_filesystem


def connect() -> paramiko.SFTPClient:
    """Opens an SFTP session with the host's known key and the vendor's key."""
    client = paramiko.SSHClient()
    client.load_host_keys("/etc/quollara/known_hosts")
    client.connect(
        "sftp.vendor.example",
        username="acme",
        key_filename="/secrets/vendor_key",
    )
    return client.open_sftp()


prices = qa.sources.File(
    "sftp://sftp.vendor.example/outbound/prices.csv",
    filesystem=sftp_filesystem(connect),
)
```

A supplied SFTP filesystem caches the connection across reads for the lifetime
of its handler.

## Source evidence

Inspect `result.source.files` after a completed read for each URI, size,
reported modification time when available and SHA-256. A `File` fingerprint
covers the data it read: its bytes, or the selected archive member's. A
`Folder` fingerprint covers the data of its files, without their names. Put
credentials in the platform configuration and use credential-free paths. A
location that holds a password is refused, since records keep locations; use an
SSH key instead.

An explicit missing-file finding fails the delivery. A connection or permission
error can prevent the run from deciding availability. See [Folders](folders.md)
for layouts and [Add a storage service](storage-services.md) to read from
another service.
