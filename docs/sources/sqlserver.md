# SQL Server

<!-- live -->
<!-- service: sqlserver -->

`qa.sources.SQLServer` checks a table where it is, with `SQLServerRuntime`:
the checks run as SQL in the server, and only the failing rows you ask for
leave it. A run reads the table in one snapshot transaction, so every check
sees the same rows while other sessions keep writing. SQL Server 2019 and
2022 are supported.

Install the extra for SQL Server, with pip or uv:

```bash
pip install "quollara[sqlserver]"
uv add "quollara[sqlserver]"
```

On Linux, also install the system libraries that mssql-python lists for your
distribution.

## Prepare the database

A snapshot transaction needs snapshot isolation in the database. Ask the
administrator to allow it, and to let the login read the table:

```sql
ALTER DATABASE sales SET ALLOW_SNAPSHOT_ISOLATION ON;
GRANT SELECT ON dbo.orders TO checks;
```

## Connect to SQL Server

Quollara connects with mssql-python, Microsoft's driver for Python. The
connection needs these settings.

| Setting | What it is | Connection string keyword |
| --- | --- | --- |
| Server | The address of the server and its port, such as `127.0.0.1,14330`. The port is 1433 by default. | `Server` |
| Database | The database that holds the table. | `Database` |
| Login | The SQL Server login that reads the table. | `UID` |
| Password | The password of the login. | `PWD` |
| TLS | Whether the connection is encrypted, and how the server's certificate is checked. | `Encrypt`, `TrustServerCertificate` |

The connection is encrypted, and the server's certificate is verified, by
default. `TrustServerCertificate=yes` accepts any certificate: use it only for
a test server with a self-signed certificate, as on this page. If the
certificate is not trusted, the run fails with `permission_denied`, and no
check runs. Quollara never records the connection settings, and never shows
them in an error.

You can provide these settings in two ways: pass a connection string, or pass
a function that connects.

### Choose how to provide the settings

Pass a connection string when one string holds the settings: for example, a
string that your code reads from a secret store. Pass a function that
connects when the settings must be read again for each run: for example, when
the password changes on a schedule. The source keeps a connection string as
you made it, and calls a function at each run.

### Pass a connection string

1. Get the connection string. In this example, `read_secret` stands for your
   secret store's client. Replace it with your own client, such as Vault or
   AWS Secrets Manager.

    ```text
    Server=127.0.0.1,14330;Database=sales;UID=checks;PWD=...;TrustServerCertificate=yes
    ```

2. Pass it to the source with `connection_string=`, and run the suite.

    ```python
    import os

    import quollara as qa
    from quollara.runtimes.sqlserver import SQLServerRuntime


    def read_secret(name: str) -> str:
        """Returns a secret. Replace it with your secret store's client."""
        return os.environ[name]


    sales = qa.sources.SQLServer(
        connection_string=read_secret("SALES_DB_CONNECTION"),
    )
    orders = sales.table("orders", schema="dbo", order_by=["order_id"])
    suite = qa.Suite(
        "orders",
        dataset=orders,
        checks=[
            qa.rules.NotNull("amount"),
            qa.rules.Between("amount", 0, None),
        ],
    )
    result = qa.run(suite, runtime=SQLServerRuntime())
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

### Pass a function that connects

1. Write a function that returns a new mssql-python connection. Pass each
   setting as a keyword argument, with the name of its connection string
   keyword.
2. Pass the function to the source with `connect=`.

```python
import mssql_python


def connect_to_sales() -> mssql_python.Connection:
    """Connects to the sales database with the password from the secret store."""
    return mssql_python.connect(
        Server="127.0.0.1,14330",
        Database="sales",
        UID="checks",
        PWD=read_secret("SALES_DB_PASSWORD"),
        TrustServerCertificate="yes",
        timeout=60,
    )


sales = qa.sources.SQLServer(connect=connect_to_sales)
suite = qa.Suite(
    "orders",
    dataset=sales.table("orders", order_by=["order_id"]),
    checks=[qa.rules.NotNull("amount")],
)
result = qa.run(suite, runtime=SQLServerRuntime())
record = qa.report.to_json(result)
print(f"Run status:          {result.status.value}")
print(f"Source:              {result.source.name}")
print(f"Password in record:  {read_secret('SALES_DB_PASSWORD') in record}")
```

```text
Run status:          failed
Source:              sqlserver://sales/dbo/orders
Password in record:  False
```

Each run calls the function for a new connection, and closes the connection
when it ends. `timeout=` in the function limits the time to connect; the
source sets the time limit of each statement.

### When the server refuses the login

If the server refuses the connection, `qa.run` does not raise an exception.
The run stops before the checks and records the reason.

```python
def connect_with_wrong_password() -> mssql_python.Connection:
    """Connects with a password the server refuses."""
    return mssql_python.connect(
        Server="127.0.0.1,14330",
        Database="sales",
        UID="checks",
        PWD="not-the-password",
        TrustServerCertificate="yes",
    )


sales = qa.sources.SQLServer(connect=connect_with_wrong_password)
suite = qa.Suite(
    "orders",
    dataset=sales.table("orders", order_by=["order_id"]),
    checks=[qa.rules.NotNull("amount")],
)
refused = qa.run(suite, runtime=SQLServerRuntime())
print(f"Run status:    {refused.status.value}")
print(f"Error:         {refused.error.type.value}")
print(f"Message:       {refused.error.message}")
print(f"Check status:  {refused.checks[0].status.value}")
```

```text
Run status:    error
Error:         permission_denied
Message:       Could not read dataset 'dbo.orders': SQL Server refused the login (28000). Check the login, its password and the database name. The full error is in the 'quollara' log. No check ran.
Check status:  not_run
```

## Check a daily partition

When a table grows by one partition for each day, check the rows of one day
as a delivery with `TablePartition`.

```python
from datetime import date

sales = qa.sources.SQLServer(
    connection_string=read_secret("SALES_DB_CONNECTION")
)
runs = {}
for day in (date(2026, 11, 13), date(2026, 11, 14)):
    suite = qa.Suite(
        "orders",
        dataset=sales.table("orders", order_by=["order_id"]),
        delivery=qa.Delivery(
            availability=qa.delivery.TablePartition(order_date=day)
        ),
        checks=[qa.rules.Between("amount", 0, None)],
    )
    result = qa.run(suite, runtime=SQLServerRuntime())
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
columns it found.

```python
read = runs[date(2026, 11, 13)].source
print(f"Source:   {read.name}")
print(f"Held as:  {read.consistency.value}")
print("Columns:")
for column in read.columns:
    print(f"  {column.column_name}: {column.data_type}")
```

```text
Source:   sqlserver://sales/dbo/orders
Held as:  transaction
Columns:
  order_id: int32
  order_date: date32[day]
  amount: decimal128(10, 2)
  status: string
```

The record also keeps the version of SQL Server that computed the checks, and
the database's compatibility level. SQL Server gives no time for the data and
no fingerprint of the rows: the snapshot identifies them. The snapshot keeps
older versions of changed rows in `tempdb` until the run ends. Each run uses
its own connection and a temporary table. Each statement, and the connection
that a connection string opens, has a time limit of 60 seconds, which
`timeout=` on the source changes. A unique `order_by` makes the failing rows
you load the same on every run of the same data. See [How a run holds its
read](../runtimes/held-read.md).

## Types and expressions

Write table and column names as the database keeps them. Text comparison
respects Unicode characters, case, accents and trailing spaces. `datetime2`
and `time` are read to the microsecond. `datetime`, `datetimeoffset`, finer
precision, XML, spatial types and `sql_variant` are
[unreadable](README.md#columns-quollara-cannot-read). A check that needs an
unreadable type, or a regular expression, returns `error`. An integer or
decimal overflow makes its row invalid. Failing rows hold the readable
columns: a text value with invalid Unicode is loaded as missing, and
`left_out` on the failing rows lists the columns left out.
