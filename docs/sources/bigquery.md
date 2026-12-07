# BigQuery

<!-- live -->
<!-- service: bigquery -->

`qa.sources.BigQuery` checks a table where it is, with `BigQueryRuntime`: the
checks run as query jobs in BigQuery, and only the failing rows you ask for
leave it. A run reads the table as it was at one moment, through time travel,
so every check sees the same rows while other jobs keep loading.

Install the extra for BigQuery, with pip or uv:

```bash
pip install "quollara[bigquery]"
uv add "quollara[bigquery]"
```

## Connect to BigQuery

Quollara connects with the BigQuery client for Python. The client needs these
settings.

| Setting | What it is | From the environment | As a parameter |
| --- | --- | --- | --- |
| Project | The project where the query jobs run, and are billed. | `GOOGLE_CLOUD_PROJECT` | `project=` on the source, or on the client |
| Location | Where the jobs run, such as `US`: the location of the table's dataset. | Not used | `location=` on the source, or on the client |
| Credentials | The identity that runs the jobs. | Application Default Credentials: the key file that `GOOGLE_APPLICATION_CREDENTIALS` names; else the credentials of `gcloud auth application-default login`; else the service account of the machine on Google Cloud | `credentials=` on a `bigquery.Client` |

The identity needs the role BigQuery Job User on the project, and BigQuery
Data Viewer on the table. Each job may bill at most 1 GiB, which
`maximum_bytes_billed=` on the source changes.

You can provide the credentials in two ways: use the Application Default
Credentials of the machine, or pass a client as a parameter.

### Choose how to provide the credentials

Use the Application Default Credentials when the machine has them: on Google
Cloud, with the service account of the workload, or on a workstation, after
`gcloud auth application-default login`. Pass a client when your code gets a
short-lived token from a token service, or when it already has a client.

### Use the Application Default Credentials

1. Sign in on a workstation, and set the project. On Google Cloud, the
   service account of the workload signs in for you.

    ```bash
    gcloud auth application-default login
    export GOOGLE_CLOUD_PROJECT=my-project
    ```

2. Run the suite. Name the table in full, as `project.dataset.table`.

    ```python
    import os

    import quollara as qa
    from quollara.runtimes.bigquery import BigQueryRuntime

    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    warehouse = qa.sources.BigQuery(location="US")
    orders = warehouse.table(
        f"{project}.quollara_docs.orders",
        order_by=["order_id"],
    )
    suite = qa.Suite(
        "orders",
        dataset=orders,
        checks=[
            qa.rules.NotNull("amount"),
            qa.rules.Between("amount", 0, None),
        ],
    )
    result = qa.run(suite, runtime=BigQueryRuntime())
    print(f"Run status:  {result.status.value}")
    for check in result.checks:
        print(check.check_id)
        print(f"  Status:   {check.status.value}")
        print(f"  Message:  {check.message}")
    ```

    ```text
    Run status:  failed
    not_null:amount
      Status:   failed
      Message:  1 of 4 rows is missing amount
    between:amount
      Status:   failed
      Message:  1 of 3 values is below 0; values range from -5.00 to 40.00
    ```

### Pass a client as a parameter

1. Get a token from where your team keeps it. In this example, `read_secret`
   stands for your token service or secret store. Replace it with your own
   client.
2. Make a `bigquery.Client` with the project, the location and the
   credentials.
3. Pass the client to the source with `client=`.

```python
import google.oauth2.credentials
from google.cloud import bigquery


def read_secret(name: str) -> str:
    """Returns a secret. Replace it with your token service's client."""
    return os.environ[name]


def warehouse_client(token: str) -> bigquery.Client:
    """Returns a BigQuery client that uses a token from the token service."""
    return bigquery.Client(
        project=project,
        location="US",
        credentials=google.oauth2.credentials.Credentials(token),
    )


client = warehouse_client(read_secret("BIGQUERY_ACCESS_TOKEN"))
warehouse = qa.sources.BigQuery(client=client)
suite = qa.Suite(
    "orders",
    dataset=warehouse.table(f"{project}.quollara_docs.orders"),
    checks=[qa.rules.NotNull("amount")],
)
result = qa.run(suite, runtime=BigQueryRuntime())
record = qa.report.to_json(result)
print(f"Run status:       {result.status.value}")
print(f"Source:           {result.source.name}")
print(f"Token in record:  {read_secret('BIGQUERY_ACCESS_TOKEN') in record}")
```

```text
Run status:       failed
Source:           bigquery://my-project.quollara_docs.orders
Token in record:  False
```

The client stays yours: the run does not close it. Without `client=`, each
run makes its own client and closes it.

### When Google refuses the credentials

If Google refuses the credentials, `qa.run` does not raise an exception. The
run stops before the checks and records the reason.

```python
warehouse = qa.sources.BigQuery(client=warehouse_client("not-a-token"))
suite = qa.Suite(
    "orders",
    dataset=warehouse.table(f"{project}.quollara_docs.orders"),
    checks=[qa.rules.NotNull("amount")],
)
refused = qa.run(suite, runtime=BigQueryRuntime())
print(f"Run status:    {refused.status.value}")
print(f"Error:         {refused.error.type.value}")
print(f"Message:       {refused.error.message}")
print(f"Check status:  {refused.checks[0].status.value}")
```

```text
Run status:    error
Error:         permission_denied
Message:       Could not read dataset 'my-project.quollara_docs.orders': BigQuery refused the credentials (RefreshError). Sign in again with gcloud auth application-default login, or check the credentials of the client you give the source. The full error is in the 'quollara' log. No check ran.
Check status:  not_run
```

## Limit what a run bills

Each query job of a run may bill at most `maximum_bytes_billed`. A job that
would bill more is refused before it runs, and the run records why.

```python
capped = qa.sources.BigQuery(location="US", maximum_bytes_billed=1)
suite = qa.Suite(
    "orders",
    dataset=capped.table(f"{project}.quollara_docs.orders"),
    checks=[qa.rules.NotNull("amount")],
)
over = qa.run(suite, runtime=BigQueryRuntime())
print(f"Run status:  {over.status.value}")
print(f"Error:       {over.error.type.value}")
print(f"Message:     {over.error.message}")
```

```text
Run status:  error
Error:       limit_exceeded
Message:     Could not compute the checks: BigQuery refused the query: it would bill more than maximum_bytes_billed allows (bytesBilledLimitExceeded). Raise maximum_bytes_billed, or check fewer rows with where=. The full error is in the 'quollara' log. No check ran.
```

BigQuery bills each query at least 10 MB. To bill less, check fewer rows with
the suite's `where=`, or one partition with a delivery.

## Check a daily partition

When a table grows by one partition for each day, check the rows of one day
as a delivery with `TablePartition`. A table that requires a partition filter
needs one: a delivery or the suite's `where=` on the partitioning column.

```python
from datetime import date

warehouse = qa.sources.BigQuery(location="US")
runs = {}
for day in (date(2026, 11, 13), date(2026, 11, 14)):
    suite = qa.Suite(
        "orders",
        dataset=warehouse.table(
            f"{project}.quollara_docs.orders",
            order_by=["order_id"],
        ),
        delivery=qa.Delivery(
            availability=qa.delivery.TablePartition(order_date=day)
        ),
        checks=[qa.rules.Between("amount", 0, None)],
    )
    result = qa.run(suite, runtime=BigQueryRuntime())
    runs[day] = result
    print(day)
    print(f"  Availability:  {result.delivery.availability.status.value}")
    print(f"  Rows:          {result.row_count}")
    print(f"  Check:         {result.checks[0].status.value}")
```

```text
2026-11-13
  Availability:  passed
  Rows:          1
  Check:         passed
2026-11-14
  Availability:  failed
  Rows:          0
  Check:         not_run
```

See [Deliveries](../deliveries/README.md) for the steps of a delivery.

## What the record keeps

The result says which table the run read, how it held the read, the moment
it read, and the query jobs of the run.

```python
run = runs[date(2026, 11, 13)]
read = run.source
print(f"Source:      {read.name}")
print(f"Held as:     {read.consistency.value}")
print(f"Data as of:  {read.data_as_of.isoformat()}")
print("Query jobs:")
for step in ("read", "compute"):
    jobs = [job for job in run.engine_jobs if job.step.value == step]
    print(f"  {step}: {len(jobs)}")
```

```text
Source:      bigquery://my-project.quollara_docs.orders
Held as:     time_travel
Data as of:  2026-12-07T03:05:02.740449+00:00
Query jobs:
  read: 1
  compute: 2
```

Each job ID in `run.engine_jobs` finds the job, and what it billed, in
BigQuery's job history. Each job also has the label `quollara_run_id`, so
`INFORMATION_SCHEMA.JOBS` finds all the jobs of a run. The record keeps the
table's etag as its fingerprint. Each job has a time limit of 60 seconds,
which `timeout=` changes. A unique `order_by` makes the failing rows you load
the same on every run of the same data. See [How a run holds its
read](../runtimes/held-read.md).

## Types and expressions

Integer columns read as `int64`. A `NUMERIC` or `BIGNUMERIC` with a precision
and scale keeps them. JSON permits presence checks. `BIGNUMERIC` without a
precision, `GEOGRAPHY` and `INTERVAL` are
[unreadable](README.md#columns-quollara-cannot-read): a check that needs one
returns `error`, and failing rows leave it out. Read native tables: a view or
an external table has no time travel.
