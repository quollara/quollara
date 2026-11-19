# Sources

A source says where data lives. Creating one reads nothing, so you can define
suites where your scheduler imports them. Each run reads the source once, so a
run always checks the data as it is at that moment, and records what it read.

How the data is read depends on the runtime that runs the checks. The default
runtime, Polars, reads data in memory, files, folders and CKAN tables into a snapshot in
your process. The runtimes of BigQuery, Snowflake, SQL Server, Trino, PostgreSQL, MySQL and
Spark check
their own tables inside the engine, without moving the data; each needs its
extra, as the [README](../../README.md#install) explains.

| Source | Page | Runtime |
| --- | --- | --- |
| `qa.sources.InMemory` | [Data in memory](in-memory.md) | Polars |
| `qa.sources.File` | [Files](files.md) | Polars |
| `qa.sources.Folder` | [Folders of files](folders.md) | Polars |
| `s3://`, `gs://`, `sftp://` locations | [Files in S3, Cloud Storage and on SFTP servers](stores.md) | Polars |
| `qa.sources.Ckan` | [CKAN open-data portals](ckan.md) | Polars |
| `qa.sources.BigQuery` | [BigQuery tables](bigquery.md) | `BigQueryRuntime` |
| `qa.sources.SparkDataFrame` | [Spark DataFrames](spark.md) | `SparkRuntime` |
| `qa.sources.SQLServer` | [SQL Server tables](sqlserver.md) | `SQLServerRuntime` |
| `qa.sources.Trino` | [Trino tables and views](trino.md) | `TrinoRuntime` |
| `qa.sources.PostgreSQL` | [PostgreSQL tables](postgresql.md) | `PostgreSQLRuntime` |
| `qa.sources.MySQL` | [MySQL tables](mysql.md) | `MySQLRuntime` |
| `qa.sources.Snowflake` | [Snowflake tables](snowflake.md) | `SnowflakeRuntime` |

Every source records, with each run, where the data came from, when it is as
of, how the read was held consistent, and a fingerprint of what was read
where one is available. [Results](../results.md#what-the-run-read) explains
those fields, and what each source can promise.

Files and CKAN resources share format readers, `qa.formats.Csv` and
`qa.formats.Parquet`, which say how the bytes become a table. A reader is
reusable, so one set of settings can serve several sources.
