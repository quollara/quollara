# Files

`qa.sources.File` reads one CSV or Parquet file from a local path, an http(s)
URL, or a [store](stores.md): S3, Cloud Storage or an SFTP server. The format comes from
the file's extension, or from `format=`, which also holds every reading
setting.

```python
from pathlib import Path

import pyarrow as pa

import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

Path("orders.csv").write_text(
    "order_id,quantity,status\n1,5,new\n2,NA,paid\n3,ten,paid\n", encoding="utf-8"
)
orders = qa.sources.File(
    "orders.csv", format=qa.formats.Csv(schema={"quantity": pa.int64()})
)
result = qa.run(
    qa.Suite(
        "orders",
        dataset=orders,
        checks=[qa.rules.Between("quantity", 1, 100)],
        missing=qa.Missing([qa.NAN], quantity=["NA"]),
    ), runtime=PolarsRuntime()
)
check = result.check("between:quantity")
print(check.passing, check.skipped, check.invalid)
print(result.warnings[0].message)
```

```text
1 1 1
1 of 3 values in quantity is not a valid int64. If it marks a missing value, list it for the column in the suite's missing=; otherwise fix the data.
```

## Columns are text unless you declare them

A CSV file's columns are read as text, exactly as written, unless you declare
their types in the reader's `schema=`, so `01234` stays `01234`. A range
check on a text column is an `ERROR` that names the column and its type, such
as `between cannot compare col('quantity') (string) with 1 (integer)`;
declare the column's type to compare numbers. A
[delivery's](../delivery.md) expected schema checks the columns as read and
never changes their types, so a column it agrees as a number is declared
here too.

A declared column the file does not have is not an error of reading: its
type applies to no column, and the rest of the file is read. A delivery's
expected schema then says the column is missing, and a check on it is an
`ERROR` that says so, as for any column the data lacks.

The declared types are integers, floats, `decimal128`, `bool`, `date32`,
timestamps with or without a time zone, times, and text. Any other type is
refused when the reader is made. Parquet files keep their own types.

## A value its type cannot hold makes only its row invalid

A run reads each declared column as its type, by Quollara's own rules
(`quollara.core.parse`), which accept what Arrow's CSV reader accepts for
valid data. Each value is then missing, valid, or invalid. In the example
above, `NA` is missing because the suite's `missing=` lists it for
`quantity`, and `ten` is invalid because it is not an integer.

A check counts the rows with an invalid value it reads as `invalid`, and
judges every other row. The run adds one warning per column with invalid
values, with the counts in its `details`, and its message says how to fix it.
No value is quoted in the result or in a report; the failing-row view's
`invalid(check)` gives those rows as they were written. Failing rows are the
rows as read, so a declared column holds its text there.

## Missing values

An empty field has no value, since a CSV file has no other way to write one.
Any other text that marks a missing value, such as `NA`, is your decision,
never Quollara's guess, and it is the suite's, for every source alike: list
it for its column in the suite's `missing=` (see
[what counts as missing](../checks.md#what-counts-as-missing)). A marker in a
declared column is compared with the text as written, before the text is read
as the column's type, so it is missing, not invalid.

## Format readers

How a file's bytes are read is its reader's alone. A reader is made once and
can be shared by every file and CKAN source:

```python
csv = qa.formats.Csv(schema={"quantity": pa.int64()})
orders = qa.sources.File("orders.csv", format=csv)
parquet = qa.sources.File("orders.parquet", format=qa.formats.Parquet())
```

A reader of your own implements `quollara.core.format.Format`: it receives
the bytes a source acquired and returns a `ReadResult`, which holds the parsed
table and details of how it was read.

Use `qa.formats.Csv(delimiter=";")` for another separator, and
`encoding="cp1252"` for a file in that encoding. UTF-8 is the default, and a
value that cannot be decoded is reported, never replaced with a guessed
character.

## ZIP archives

`member=` selects a file inside a ZIP archive. An archive that holds exactly
one file needs no `member=`; one that holds several needs it.

What an archive holds is the data's to decide, so an archive without the
member, or with several files and no `member=`, cannot be read. The run's
error is `invalid_data`, and a [delivery](../delivery.md) records that it
cannot be read, with the reason `zip_member_missing` or
`zip_member_ambiguous`.

```python
archived = qa.sources.File(
    "requests.zip", member="requests.csv", format=qa.formats.Csv(encoding="cp1252")
)
```

Quollara's own readers read no other compression. A custom reader given as
`format=` receives compressed bytes as they are.

## Files in object storage and on SFTP servers

A file at an `s3://`, `gs://` or `sftp://` location is read from where it is
kept, with the platform's own credentials: the AWS chain, Google Application
Default Credentials, or your SSH keys. [Stores](stores.md) explains each,
and how to give a store settings of its own.

<!-- skip: needs an S3 bucket and credentials -->
```python
prices = qa.sources.File("s3://landing/prices/prices_20261112.csv")
```

## What a run records

Each run copies the file and checks that the copy is complete; a local or
stored file is also checked for changes in size and modification time while
it is copied. The
record holds the file's location, its modification time, when the copy
completed, and its SHA-256. For a ZIP archive, the fingerprint is the
archive's SHA-256, and the record's details keep the member's fingerprint and
the reading options used. A complete download over HTTP cannot tell whether
the publisher changed the file while it was written. A URL's password and
query are never recorded, so a presigned URL's signature stays out of every
record and report.

## Files that cannot be read

Reading is strict, so a file that cannot be read stops the run with a source
error, and no check runs. A file whose rows have the wrong number of fields is
one: the error counts those rows and gives their row numbers, without their
values. A quoted field that is never closed, or has text after its closing
quote, is another, since the rows after it could be read as part of its text;
the error gives the row where the field starts. A quote inside a field that
does not start with one, as in `12" pipe`, is part of the field's text.
