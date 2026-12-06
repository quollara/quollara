# Add a storage service

`File` and `Folder` read from local paths, HTTP(S), S3, Google Cloud Storage
and SFTP. To read from another storage service, add a store: a class that
maps the service's URI scheme, such as `exampleorders://`, to an Arrow
filesystem and a path. Importing the class registers its schemes.

Your formats, deliveries and checks then work on the new service unchanged.

## Store declaration

Implement the filesystem lookup in a module your job imports once.

```python
from pathlib import Path
import pyarrow.fs as pafs
import quollara as qa
from quollara.sources.stores import Store


class ExampleStore(Store):
    """Serves exampleorders:// locations from the local filesystem."""

    schemes = ("exampleorders",)
    title = "Example orders"

    def reach(self, uri: str) -> tuple[pafs.FileSystem, str]:
        """Returns the filesystem that holds a location, and its path there."""
        return pafs.LocalFileSystem(), self.path(uri)
```

The default `check(uri)` requires a bucket and path. The default `path(uri)`
joins them as a filesystem-relative path. Override both when your URI
convention differs. Keep `path` consistent with `reach` because an explicit
`filesystem=` uses that path. A scheme can have only one registered provider.

## File and folder reads

Read a single file and its parent through the registered scheme.

```python
folder = Path("orders/incoming")
folder.mkdir(parents=True)
(folder / "one.csv").write_text("id\n001\n", encoding="utf-8")
base = "exampleorders://orders/incoming"
for source in [
    qa.sources.File(base + "/one.csv"),
    qa.sources.Folder(base, format="csv"),
]:
    read = source.snapshot()
    print(type(source).__name__)
    print(f"  Values of id:        {read.table.column('id').to_pylist()}")
    print(f"  Fingerprint covers:  {read.info.fingerprint_covers}")
```

```text
File
  Values of id:        ['001']
  Fingerprint covers:  file
Folder
  Values of id:        ['001']
  Fingerprint covers:  files
```

Keep URI validation free of network access. Open connections inside `reach`.
Raise `StoreFailure` with a safe message and an error type when the adapter can
classify an access failure. See [S3](s3.md), [Google Cloud
Storage](gcs.md) and [SFTP](sftp.md) for built-in stores.
