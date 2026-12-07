# Trino

<!-- live -->
<!-- service: trino -->

`qa.sources.Trino` checks a table where it is, with `TrinoRuntime`: the checks
run as SQL in Trino, and only the failing rows you ask for leave it. A run
reads an Iceberg or Delta Lake table at one version of the table, so every
check sees the same rows while other jobs keep writing. Any other table, and
any view, is copied once into a working schema, and the checks read the copy.
Trino 484 is tested.

Install the extra for Trino, with pip or uv:

```bash
pip install "quollara[trino]"
uv add "quollara[trino]"
```

## Connect to Trino

Quollara connects with the Trino client for Python. The connection needs
these settings.

| Setting | What it is | `trino.dbapi.connect` parameter |
| --- | --- | --- |
| Host and port | The address of the coordinator. | `host`, `port` |
| User | The user that reads the table. | `user` |
| Password | The password of the user, when Trino signs in users with passwords. | `auth=BasicAuthentication(user, password)` |
| TLS | HTTPS, and the certificate authority that signed the server's certificate. Without `verify=`, the authorities that the machine trusts are used. | `http_scheme="https"`, `verify` |

Trino accepts a password only over HTTPS. The user needs `SELECT` on the
table. The catalog and schema are not connection settings: name them when you
select the table. Quollara never records the connection settings, and never
shows them in an error.

Provide the settings in a function that returns a new connection:

1. Write a function that returns a new Trino connection. In this example,
   `read_secret` stands for your secret store's client. Replace it with your
   own client, such as Vault or AWS Secrets Manager.
2. Pass the function to the source with `connect=`.
3. Select the table with its catalog and schema, and run the suite.

```python
import os

import trino
from trino.auth import BasicAuthentication

import quollara as qa
from quollara.runtimes.trino import TrinoRuntime


def read_secret(name: str) -> str:
    """Returns a secret. Replace it with your secret store's client."""
    return os.environ[name]


def connect_to_trino() -> trino.dbapi.Connection:
    """Connects to Trino with the password from the secret store."""
    return trino.dbapi.connect(
        host="localhost",
        port=18443,
        user="checks",
        auth=BasicAuthentication("checks", read_secret("TRINO_PASSWORD")),
        http_scheme="https",
        verify=os.environ["TRINO_CA_BUNDLE"],
    )


lake = qa.sources.Trino(connect=connect_to_trino)
orders = lake.table(
    "orders",
    catalog="lake",
    schema="sales",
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
result = qa.run(suite, runtime=TrinoRuntime())
record = qa.report.to_json(result)
print(f"Run status:          {result.status.value}")
for check in result.checks:
    print(check.check_id)
    print(f"  Status:   {check.status.value}")
    print(f"  Message:  {check.message}")
print(f"Password in record:  {read_secret('TRINO_PASSWORD') in record}")
```

```text
Run status:          failed
not_null:amount
  Status:   failed
  Message:  1 of 4 rows is missing amount
between:amount
  Status:   failed
  Message:  1 of 3 values is below 0; values range from -5.00 to 40.00
Password in record:  False
```

Each run calls the function for a new connection, and closes the connection
when it ends. Set HTTP time limits in the function, such as
`request_timeout=`; the source sets the time limit of each query.

### When Trino refuses the password

If Trino refuses the connection, `qa.run` does not raise an exception. The
run stops before the checks and records the reason.

```python
def connect_with_wrong_password() -> trino.dbapi.Connection:
    """Connects with a password Trino refuses."""
    return trino.dbapi.connect(
        host="localhost",
        port=18443,
        user="checks",
        auth=BasicAuthentication("checks", "not-the-password"),
        http_scheme="https",
        verify=os.environ["TRINO_CA_BUNDLE"],
    )


refusing = qa.sources.Trino(connect=connect_with_wrong_password)
suite = qa.Suite(
    "orders",
    dataset=refusing.table("orders", catalog="lake", schema="sales"),
    checks=[qa.rules.NotNull("amount")],
)
refused = qa.run(suite, runtime=TrinoRuntime())
print(f"Run status:    {refused.status.value}")
print(f"Error:         {refused.error.type.value}")
print(f"Message:       {refused.error.message}")
print(f"Check status:  {refused.checks[0].status.value}")
```

```text
Run status:    error
Error:         permission_denied
Message:       Could not read dataset 'lake.sales.orders': Trino refused the login (HttpError). Check the user and the password that the connect function passes. The full error is in the 'quollara' log. No check ran.
Check status:  not_run
```

A certificate that the client does not trust also fails the run with
`permission_denied`, and says what to check.

## Check a table without versions

A table in another connector, such as `memory` or a database, and a view
have no version to pin. To check one, give the source a working catalog and
schema, where the run can create, read and drop a table.

```python
lake = qa.sources.Trino(
    connect=connect_to_trino,
    working_catalog="memory",
    working_schema="quality_work",
)
suite = qa.Suite(
    "orders",
    dataset=lake.table("orders", catalog="memory", schema="sales"),
    checks=[qa.rules.NotNull("amount")],
)
copied = qa.run(suite, runtime=TrinoRuntime())
print(f"Run status:  {copied.status.value}")
print(f"Held as:     {copied.source.consistency.value}")
```

```text
Run status:  failed
Held as:     working_copy
```

The run copies every column, and only the rows that the suite's `where=`
selects, into a table named `_quollara_read_...`, and drops it when it ends.
The working catalog must hold every column type exactly. The copy is as
consistent as the connector it reads from. If the process stops during a
run, the copy can remain: drop it after the run. Without a working catalog,
the run fails with `invalid_definition`, and no check runs.

## Check a daily partition

When a table grows by one partition for each day, check the rows of one day
as a delivery with `TablePartition`.

```python
from datetime import date

lake = qa.sources.Trino(connect=connect_to_trino)
runs = {}
for day in (date(2026, 11, 13), date(2026, 11, 14)):
    suite = qa.Suite(
        "orders",
        dataset=lake.table(
            "orders",
            catalog="lake",
            schema="sales",
            order_by=["order_id"],
        ),
        delivery=qa.Delivery(
            availability=qa.delivery.TablePartition(order_date=day)
        ),
        checks=[qa.rules.Between("amount", 0, None)],
    )
    result = qa.run(suite, runtime=TrinoRuntime())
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

The result says which table the run read, how it held the read, and the
version it read. For an Iceberg table, the version is the ID of the table's
snapshot.

```python
read = runs[date(2026, 11, 13)].source
with connect_to_trino() as connection:
    cursor = connection.cursor()
    cursor.execute(
        'SELECT snapshot_id FROM lake.sales."orders$snapshots" '
        "ORDER BY committed_at DESC LIMIT 1"
    )
    latest = cursor.fetchall()[0][0]
print(f"Source:                     {read.name}")
print(f"Held as:                    {read.consistency.value}")
print(f"Version is latest snapshot: {read.fingerprint == str(latest)}")
print(
    f"Queries:                    {len(runs[date(2026, 11, 13)].engine_jobs)}"
)
```

```text
Source:                     trino://lake/sales/orders
Held as:                    table_version
Version is latest snapshot: True
Queries:                    10
```

For a Delta Lake table, the version is the table's version number.
`result.engine_jobs` lists the ID of every query of the run, which finds it
in Trino's web UI and logs. The record also keeps the version of Trino. Each
query has a time limit of 60 seconds on the server, which `timeout=` changes.
A unique `order_by` makes the failing rows you load the same on every run of
the same data. See [How a run holds its read](../runtimes/held-read.md).

## Types and expressions

Integers, `boolean`, `real` and `double`, `varchar`, `varbinary`, decimals
through precision 38, dates, and times and timestamps to the microsecond are
read. `row` and `array` can hold these types. JSON permits presence checks.
`char`, `map`, `uuid`, intervals, `time with time zone` and finer precision
are [unreadable](README.md#columns-quollara-cannot-read): a check that needs
one returns `error`, and failing rows leave it out.
