"""Native BigQuery tables, read in place by a compatible SQL runtime."""

from quollara.sources.bigquery._source import BigQuery, BigQueryTable

__all__ = ["BigQuery", "BigQueryTable"]
