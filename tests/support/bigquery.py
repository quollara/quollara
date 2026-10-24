"""Native BigQuery fixtures, seeded explicitly outside the SDK."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from typing import Any, cast

import pytest
from google.cloud import bigquery

import quollara as qa
from quollara.sources.bigquery import BigQueryTable


@pytest.fixture(scope="module")
def native_table() -> Iterator[BigQueryTable]:
    project = os.environ.get("QUOLLARA_BIGQUERY_PROJECT")
    if project is None:
        pytest.skip("set QUOLLARA_BIGQUERY_PROJECT for live BigQuery tests")
    location = os.environ.get("QUOLLARA_BIGQUERY_LOCATION", "US")
    dataset_id = os.environ.get("QUOLLARA_BIGQUERY_DATASET", "quollara_spike")
    client = bigquery.Client(project=project, location=location)
    dataset = bigquery.Dataset(f"{project}.{dataset_id}")
    dataset.location = location
    client.create_dataset(dataset, exists_ok=True)
    table_id = f"{project}.{dataset_id}.uat_{uuid.uuid4().hex}"
    config = bigquery.QueryJobConfig(maximum_bytes_billed=50 * 1024**2)
    try:
        client.query(
            f"""CREATE TABLE `{table_id}` (
            id INT64, sku STRING, status STRING, active BOOL,
            n INT64, other INT64, f FLOAT64, g FLOAT64, amount NUMERIC(10,2),
            dates STRING, created DATE, ts TIMESTAMP, local DATETIME, clock TIME,
            nested STRUCT<label STRING>, tags ARRAY<STRING>, data BYTES
        ) OPTIONS(expiration_timestamp=
            TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 1 DAY))""",
            job_config=config,
        ).result(timeout=60)
        client.query(
            f"""INSERT INTO `{table_id}` VALUES
            (1, 'A', 'paid', FALSE, 9223372036854775807, 1,
             CAST('NaN' AS FLOAT64), 1e308, 1.10, '2024-02-29', DATE '2024-02-29',
             TIMESTAMP '2024-02-29 12:00:00+00', DATETIME '2024-02-29 12:00:00',
             TIME '12:00:00', STRUCT('one'), ['a'], b'x'),
            (2, 'A', 'new', FALSE, 0, 1, CAST('NaN' AS FLOAT64), 1e308, 1.10,
             '2023-02-29', NULL, NULL, NULL, NULL, STRUCT('two'), [], b'y'),
            (3, 'B', 'paid', TRUE, -1, 1, CAST('-inf' AS FLOAT64), -1e308, NULL,
             '2024-2-29', NULL, NULL, NULL, NULL, NULL, [], NULL),
            (4, 'B', 'paid', NULL, 1, 1, NULL, 0.0, 2.20,
             NULL, NULL, NULL, NULL, NULL, NULL, [], NULL)
        """,
            job_config=config,
        ).result(timeout=60)
        yield qa.sources.BigQuery(
            project=project,
            location=location,
            client=client,
            maximum_bytes_billed=50 * 1024**2,
        ).table(table_id, name="native_fixture", order_by=["id"])
    finally:
        client.delete_table(table_id, not_found_ok=True)
        cast(Any, client).close()
