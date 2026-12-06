# Custom stores

A Store maps a URI scheme to an Arrow filesystem and path. Importing the
subclass registers its schemes. `File` and `Folder` use that mapping when
accessing data. A team can add a storage service while keeping its existing
formats, delivery requirements and checks.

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
classify an access failure. See [S3](sources/s3.md), [Google Cloud
Storage](sources/gcs.md) and [SFTP](sources/sftp.md) for built-in stores.
