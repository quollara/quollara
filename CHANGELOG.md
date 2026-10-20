# Changelog

## 0.1.0 — 2026-10-20

The first release.

### Checks
- Suites of checks, declared in Python and validated when defined:
  `NotNull`, `Unique`, `Matches`, `InSet`, `Between`, and `RowCount`, with
  `mostly`, `severity`, and `name=`.
- Custom rules: a frozen dataclass that asks for aggregations and decides
  from their values.
- One pass over the data for a whole suite, on Polars.
- A guarantee: every check computes exactly what it declares, or reports
  `ERROR` and why. `FAILED` (bad data) and `ERROR` (a check that could not
  run) are distinct.

### Data
- Every run checks a snapshot: the complete data, read once, verified, and
  recorded with its source, modification time, time taken, and SHA-256.
- Sources: `InMemory` (DataFrames, Arrow tables, dicts); `File` (local or
  `http(s)`, CSV or Parquet; CSV columns are text unless declared, and only
  empty fields are missing); `Ckan` (an open-data portal's files and
  datastore tables, with declared types and row-count verification).

### Results and reports
- Results as plain data, with `raise_for_failures()` for pipelines and a
  versioned JSON document.
- Reports: the terminal (with links), plain text, JSON, and a
  self-contained HTML page; in notebooks, a result shows its HTML report.

### Failing rows
- Destinations: `Memory`, `Parquet` (one file per run), and
  `ParquetDataset` (a partition per run), locally or in S3, GCS, or Azure.
  Every file records the run and snapshot its rows came from; a failed write
  makes the exporting checks `ERROR`.
