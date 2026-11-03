# CKAN open-data portals

`qa.sources.Ckan` checks the resources of a CKAN open-data portal. A portal
lists what each dataset offers, with the IDs of its resources, and a resource
becomes a source.

<!-- skip: needs the network -->
```python
import quollara as qa

portal = qa.sources.Ckan("https://ckan.example.org")
portal.resources("orders")    # what the dataset offers, with IDs
orders = portal.resource("resource-id", name="orders")
```

## Datastore tables

A resource in CKAN's datastore is a table. By default Quollara reads it with a
CKAN reader that applies the types the portal declares and removes CKAN's own
`_id` column. That reader builds on the same CSV reader as
[files](files.md). The source compares the table's row count before and after
it downloads the table with the rows it parsed, to verify that the read is
complete.

An explicit reader controls how that same download is read. With
`format=qa.formats.Csv()`, for example, `_id` stays and every column is text
unless you declare its type. An explicit reader still reads the datastore's
download, not the file originally uploaded.

<!-- skip: needs the network -->
```python
csv = qa.formats.Csv()
remote = portal.resource("resource-id", format=csv)
downloaded = qa.sources.File("downloaded.csv", format=csv)
```

CKAN's default reader maps the portal's `numeric` type to a 64-bit float,
which can round large exact values. A value the float would change is invalid,
as is any value its type cannot hold, and the run's warning says how to
declare the column's type. When exact numbers matter, declare a decimal type
with `schema=`, or read the text with an explicit `Csv()` reader.

## File resources

A resource that is a file is read with the same format readers as `File`, so
the same bytes and options give the same table and the same outcome.

## What a run records

CKAN offers no snapshot of a datastore table, so a replacement that keeps the
same number of rows while the table is read cannot be detected; the record's
consistency is `row_count_checked`, and its fingerprint is the SHA-256 of the
download. A file resource is copied whole, as a file is, and is a true
snapshot.
