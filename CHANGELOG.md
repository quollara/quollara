# Changelog

## 0.1.0 — unreleased

The first release. It requires Python 3.12 or later. The user guide
describes each part in full, and the README lists the extras that install
SFTP and each engine.

### Added

- `qa.Suite` declares a dataset and the checks it must pass. `qa.run` runs
  it with a runtime and returns a `qa.RunResult`.
- `qa.rules` holds fifteen built-in rules. `Satisfies` takes a condition of
  your own.
- `qa.Delivery` checks that a delivery is there, can be read and has the
  agreed schema, before the checks run. Its adapters are in `qa.delivery`,
  and folder layouts in `qa.layouts`.
- `qa.sources` reads data in memory, files and folders (local, over HTTPS,
  in S3, Google Cloud Storage or on SFTP; CSV and Parquet through
  `qa.formats`), CKAN portals, and tables in BigQuery, Snowflake, Spark,
  SQL Server, Trino, PostgreSQL and MySQL.
- Runtimes compute the checks with Polars in your Python process, or inside
  BigQuery, Snowflake, Spark, SQL Server, Trino, PostgreSQL or MySQL, with
  the same meaning on each.
- `qa.FailingRows` loads the rows that failed a check.
- `qa.testing.evaluate` tries a check on a few rows you write.
- `qa.report` shows a result in the terminal or a notebook, or as text,
  HTML or JSON. `qa.records` validates saved run records and turns many of
  them into tables.
- The Claude Code plugin `quollara`, in `plugins/quollara`, brings Claude
  into your team's data incident loop. Claude runs the loop on its own,
  handling incidents and analyzing and reporting on data quality from the
  run records, and the incident pane shows each finding with the MCP calls
  it rests on.

### Fixed

- `Between` refuses empty or reversed bounds that are numbers of different
  kinds, such as `1` and `1.0`, when it is created.
- `qa.Suite` refuses a suite, dataset or check name that is not text, which
  the run record cannot hold.
- Looking for a file over HTTP(S) asks with `GET` when the server refuses
  `HEAD`, so `FileChangedSince` can decide, and a missing file is
  `file_missing`.
- A folder records one moment for its data time and its read completion, so
  the data time never comes after the read.
- A file read with `member=` that is not a valid ZIP archive, such as a
  vendor's archive cut short under its own name, is invalid data
  (`data_invalid`), as it is for a file named `*.zip`. It was a definition
  error, which pointed at the suite and left the delivery's readable step
  undecided.
- The data version of a file or folder identifies the data read: a ZIP
  file's member, not the archive, and a folder's files without their names.
  The same data sent again, zipped again or under another name, has the
  same version. Each file's own SHA-256 still identifies it as delivered.
- A SQL Server whose certificate the client does not trust fails the run
  as `permission_denied`, with what to check. It was `unavailable`, which
  said the server could not be reached and to run again.
- Trino fails the run as `permission_denied`, with what to check, when it
  refuses the password (HTTP 401), which was `unknown`, and when the client
  does not trust its certificate, which was `unavailable` and said to run
  again.
- On a SQL engine, the smallest and largest value of a decimal column keep
  the column's scale, as in Polars: BigQuery gave `-5` and `40` for a
  `NUMERIC(10, 2)` column, in check messages and run records, where they
  are `-5.00` and `40.00`.
- When Google refuses BigQuery credentials that it found, such as a client's
  expired token, the error says that the credentials were refused, and what
  to check. It said that no credentials were found.
- A custom rule whose `metrics()` returns a condition or another value for
  each row is refused with what to do: aggregate it, such as with
  `count_where()`. It said only that the value was not an IR aggregation.
