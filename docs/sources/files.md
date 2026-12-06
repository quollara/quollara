# Files

`File` identifies one local file, an HTTP(S) resource or an object in a store.
Polars checks a copy of its bytes. The recorded digest lets a team identify the
input behind a disputed report.

## Local file

Run a presence check on a CSV file.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

from pathlib import Path

path = Path("orders.csv")
path.write_text("id,status\n001,paid\n", encoding="utf-8")


def check_file(source: qa.sources.File) -> qa.RunResult:
    """Checks that every order in a file has an ID."""
    suite = qa.Suite("orders", dataset=source, checks=[qa.rules.NotNull("id")])
    return qa.run(suite, runtime=PolarsRuntime())


result = check_file(qa.sources.File(path))
print(f"Run status:          {result.status.value}")
print(f"Fingerprint covers:  {result.source.fingerprint_covers}")
```

```text
Run status:          passed
Fingerprint covers:  file
```

## Archive members

Select the member by name when an archive contains several files.

```python
from zipfile import ZipFile

with ZipFile("batch.zip", "w") as archive:
    archive.write(path)
    archive.writestr("notes.txt", "weekly orders")

source = qa.sources.File(
    "batch.zip",
    member="orders.csv",
    format=qa.formats.Csv(),
)
result = check_file(source)
member = result.source.details["member_sha256"]
print(
    f"File read:                     {Path(result.source.files[0].location).name}"
)
print(f"Fingerprint is the member's:   {result.source.fingerprint == member}")
```

```text
File read:                     batch.zip
Fingerprint is the member's:   True
```

The extension selects the format unless you supply a reader. An archive with
one file needs no member name. The fingerprint covers the data read: the
selected member's bytes, uncompressed. The same data zipped again has the same
fingerprint. The file's SHA-256 in `result.source.files` identifies the archive
as delivered. Source details identify the selected member and its digest. A
missing or ambiguous member stops reading. With `member=`, the file is an
archive whatever its name, so a damaged or empty one is `data_invalid`. A
delivery records the corresponding readability reason.

## Copy evidence

The record includes the location, byte count, digest and modification time when
available. `File` compares size and modification time around a local or store
copy. HTTP checks the received length when the server supplies it. To look for
a file without reading it, as a delivery check does, `File` asks an HTTP(S)
server for the file's headers with `HEAD`. A server that refuses `HEAD` is
asked with `GET`, and the connection closes when the headers arrive. The download
describes the bytes received. Its completion time and the server's write time
describe different events.

[Availability](../deliveries/availability.md) checks monthly files over
HTTPS. See [File formats](formats.md) for parsing. For remote credentials and
settings see [S3](s3.md), [Google Cloud Storage](gcs.md) or [SFTP](sftp.md).
