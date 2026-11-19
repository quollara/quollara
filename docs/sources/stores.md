# Files in S3, Cloud Storage and on SFTP servers

A [file](files.md) or a [folder](folders.md) does not have to be on the
machine that runs the checks. Give its location as a URI, and Quollara reads
it from where it is kept: Amazon S3 or a store that speaks S3's protocol,
Google Cloud Storage, or an SFTP server. The source, the formats, the layouts
and the [checks on the delivery](../delivery.md) are the same as for a local
file; only the location changes.

| Where | Location | Credentials | Install |
| --- | --- | --- | --- |
| Amazon S3, and S3-compatible stores | `s3://bucket/key`, or `s3a://bucket/key` | the AWS credential chain | included |
| Google Cloud Storage | `gs://bucket/key`, or `gcs://bucket/key` | Application Default Credentials | included |
| An SFTP server | `sftp://user@host:port/path` | the SSH agent, or keys in `~/.ssh` | `quollara[sftp]` |

Creating a source connects to nothing: a store is reached when a run reads.
Quollara only reads from a store, never writes to it, and takes no keys or
passwords of its own. Credentials come from where your platform already keeps
them, and no run records them.

## S3

A location at `s3://` is read with the AWS credential chain, as the AWS
command line reads it: environment variables, the profiles in `~/.aws`, and
the role of the machine, container or pod. On a scheduler such as Airflow,
the worker's role is usually all it needs.

<!-- skip: needs an S3 bucket and credentials -->
```python
import quollara as qa

prices = qa.sources.File("s3://landing/prices/prices_20261112.csv")
```

`s3a://` names the same bucket and key; it is how Hadoop and Spark write S3
locations, so a path copied from a Spark job's configuration works as it is.
The record keeps the location as you wrote it.

A store that speaks S3's protocol, such as Ceph, Cloudflare R2 or MinIO, is
reached by setting `AWS_ENDPOINT_URL` to its address, which the AWS chain
reads. To read two accounts in one run, or a store with settings of its own,
give the source a `pyarrow.fs` filesystem you configured; its credentials stay
with it:

<!-- skip: needs an S3-compatible store -->
```python
import pyarrow.fs as pafs

store = pafs.S3FileSystem(endpoint_override="https://objects.internal:9000")
prices = qa.sources.File("s3://landing/prices.csv", filesystem=store)
```

## Cloud Storage

A location at `gs://` is read with Google's Application Default Credentials:
the service account of the machine or the workload, or, on a workstation,
the account you logged in with `gcloud auth application-default login`.

<!-- skip: needs a Cloud Storage bucket and credentials -->
```python
holdings = qa.sources.Folder(
    "gs://lake/raw/holdings/",
    format="parquet",
    layout=qa.layouts.Hive(file_date=pa.date32()),
)
```

`gcs://` names the same bucket and object. A `pyarrow.fs.GcsFileSystem` you
configured can be given as `filesystem=`, as for S3.

## SFTP

Many vendors deliver files to an SFTP server. Install the extra, which brings
the SSH library Quollara uses:

```sh
pip install 'quollara[sftp]'
```

Then give the file's location on the server. The path starts at the server's
root, so `sftp://acme@sftp.vendor.example/outbound/prices.csv` is
`/outbound/prices.csv` on that server; add `:port` after the host if it is
not 22.

<!-- skip: needs an SFTP server -->
```python
prices = qa.sources.File("sftp://acme@sftp.vendor.example/outbound/prices.csv")
```

Quollara connects as the `ssh` command does: with a key from the SSH agent
or from `~/.ssh`, as the user in the location, or your login name if there
is none. It checks the server's host key against `~/.ssh/known_hosts`, and
refuses a server whose key is not there. The run is an `ERROR`, whose
message says so:

```text
Could not read dataset 'prices.csv': sftp://acme@sftp.vendor.example/outbound/prices.csv: could not look: the server's host key is not in known_hosts. Add the server's key to ~/.ssh/known_hosts, after checking it, as ssh does on a first connection. The full error is in the 'quollara' log. No check ran.
```

A first connection with `ssh` asks you to confirm the key; Quollara never
trusts a key on its own, since a run has no one to ask. Add the key once,
with `ssh-keyscan` or by connecting with `ssh`, after checking its
fingerprint with the server's owner.

A password is never part of a location: records keep locations. For a key
file of its own, another `known_hosts`, or any other way to connect, make the
connection yourself and give it to the source. Quollara calls your function
when it first reads, and closes the connection when it is done:

<!-- skip: needs an SFTP server -->
```python
import paramiko
from quollara.sources.stores import sftp_filesystem


def connect():
    client = paramiko.SSHClient()
    client.load_host_keys("/etc/quollara/known_hosts")
    client.connect(
        "sftp.vendor.example", username="acme", key_filename="/secrets/vendor_key"
    )
    return client.open_sftp()


prices = qa.sources.File(
    "sftp://sftp.vendor.example/outbound/prices.csv",
    filesystem=sftp_filesystem(connect),
)
```

## A delivery on a store

The checks on the delivery work the same way wherever a file is kept. Here a
vendor drops a file each morning on its SFTP server, named for the day, and
the suite says that the day's file must be there and hold rows before any
check runs:

<!-- skip: needs an SFTP server -->
```python
from datetime import date

drops = qa.sources.Folder(
    "sftp://acme@sftp.vendor.example/outbound/",
    format=qa.formats.Csv(schema={"price": pa.float64()}),
    layout=qa.layouts.Names("prices_{file_date:%Y%m%d}.csv"),
)


def prices_suite(run_date: date) -> qa.Suite:
    return qa.Suite(
        "vendor_prices",
        dataset=drops,
        delivery=qa.Delivery(
            availability=qa.delivery.FilePartition(file_date=run_date)
        ),
        checks=[qa.rules.NotNull("price")],
    )
```

When the file has not arrived, the run fails and says which file it looked
for, such as `no file sftp://acme@sftp.vendor.example/outbound/prices_20261112.csv`.
A server that cannot be reached, or refuses the login, is an `ERROR` instead:
the run could not look, so it says nothing about the delivery.

## What a run records

A run copies each file it reads into a temporary folder and checks that the
copy is complete and that the file did not change while it was copied. The
record keeps each file's location, size and modification time as the store
reports them, and the SHA-256 of what was read. It keeps no credentials, and
a location never holds a password.

## Another store

Each store is a small adapter, `quollara.sources.stores.Store`, that names
the URI schemes it serves and returns a `pyarrow.fs` filesystem for a
location. Another store, such as Azure Blob Storage, is a new subclass;
files, folders and the checks on the delivery read it without change.
