# CKAN

A CKAN portal lists datasets and their resources. Choose a resource ID to
identify the input to a suite. The source obtains metadata and data when Polars
reads it. The record helps a team identify the public download behind a report.

This walkthrough uses a placeholder portal. Substitute a portal, dataset and
resource you can access. The guide skips these service calls because the
example has no fixed public payload.

## Resource discovery

List the resources published for your dataset.

<!-- skip: placeholder CKAN portal -->
```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

portal = qa.sources.Ckan("https://ckan.example.org")
for resource in portal.resources("orders"):
    print(resource.id, resource.name)
```

## Resource checks

Use the selected ID to declare a source.

<!-- skip: placeholder resource ID and column -->
```python
orders = portal.resource("resource-id", name="orders")
suite = qa.Suite(
    "orders",
    dataset=orders,
    checks=[qa.rules.NotNull("order_id")],
)
result = qa.run(suite, runtime=PolarsRuntime())
print(result.status, result.source.consistency)
```

Discovery contacts the portal immediately. Declaring a resource by ID defers
access until read time. For a datastore resource the default reader uses the
portal's column types and removes CKAN's `_id`. It maps numeric values to
float64 and identifies a conversion that would lose numeric accuracy as
invalid. Use a declared decimal type when exact numbers matter.

## Reader override

Supply an explicit CSV reader to retain the datastore dump as text.

```python
import quollara as qa

portal = qa.sources.Ckan("https://ckan.example.org")
raw = portal.resource("resource-id", format=qa.formats.Csv())
```

The explicit reader retains `_id`. A datastore read compares counts before and
after the download with the parsed rows. Its consistency is
`row_count_checked`. A replacement with the same row count can escape
detection. A file resource uses a format reader on a copy and records `copy`.
Both paths fingerprint the downloaded bytes. Use row checks on CKAN sources.
Built-in delivery adapters take file, folder or table sources. [File
formats](formats.md) describes the readers for file resources.
