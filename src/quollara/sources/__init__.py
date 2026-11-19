"""Where data comes from, through local snapshots or stable remote reads."""

# Sources depend on core and the format readers, never on rules, runtimes,
# or reports, and connectors never import each other; the import contracts
# enforce it.

from quollara.sources.bigquery import BigQuery, BigQueryTable
from quollara.sources.ckan import Ckan, CkanResource
from quollara.sources.file import File
from quollara.sources.folder import Folder
from quollara.sources.memory import InMemory
from quollara.sources.mysql import MySQL, MySQLTable
from quollara.sources.postgres import PostgreSQL, PostgreSQLTable
from quollara.sources.snowflake import Snowflake, SnowflakeTable
from quollara.sources.spark import SparkDataFrame
from quollara.sources.sqlserver import SQLServer, SQLServerTable
from quollara.sources.trino import Trino, TrinoTable

__all__ = [
    "BigQuery",
    "BigQueryTable",
    "Ckan",
    "CkanResource",
    "File",
    "Folder",
    "InMemory",
    "MySQL",
    "MySQLTable",
    "PostgreSQL",
    "PostgreSQLTable",
    "SQLServer",
    "SQLServerTable",
    "Snowflake",
    "SnowflakeTable",
    "SparkDataFrame",
    "Trino",
    "TrinoTable",
]
