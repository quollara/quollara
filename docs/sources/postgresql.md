# PostgreSQL

<!-- live -->
<!-- service: postgres -->

`qa.sources.PostgreSQL` checks a table where it is, with
`PostgreSQLRuntime`: the checks run as SQL in the database, and only the
failing rows you ask for leave it. A run reads the table in one read-only
transaction, so every check sees the same rows while other sessions keep
writing. PostgreSQL 16 or later is supported.

Install the extra for PostgreSQL, with pip or uv:

```bash
pip install "quollara[postgres]"
uv add "quollara[postgres]"
```

## Connect to PostgreSQL

Quollara connects with psycopg, as `psql` does. The connection needs these
settings.

| Setting | What it is | Environment variable | `psycopg.connect` parameter |
| --- | --- | --- | --- |
| Host | The address of the server. | `PGHOST` | `host` |
| Port | The port of the server, 5432 by default. | `PGPORT` | `port` |
| Database | The database that holds the table. | `PGDATABASE` | `dbname` |
| User | The role that reads the table. | `PGUSER` | `user` |
| Password | The password of the role. You can also keep it in `~/.pgpass`. | `PGPASSWORD` | `password` |
| TLS | Whether the connection must be encrypted, such as `require` or `verify-full`. | `PGSSLMODE` | `sslmode` |

The role needs `USAGE` on the table's schema and `SELECT` on the table.
Quollara never records the connection settings, and never shows them in an
error.

You can provide these settings in two ways: set them as environment
variables, or pass them as parameters.

### Choose how to provide the settings

Use environment variables when you can set them where the code runs. Pass the
settings as parameters when environment variables do not apply: for example,
when your code reads the password from a secret store, or when one job reads
from more than one database.

### Set the environment variables

1. Set the variables before Python starts.

    ```bash
    export PGHOST=127.0.0.1
    export PGPORT=5433
    export PGDATABASE=sales
    export PGUSER=checks
    export PGPASSWORD=...
    ```

2. Run the suite. `qa.sources.PostgreSQL()` with no arguments reads the
   settings from the environment.

    ```python
    import quollara as qa
    from quollara.runtimes.postgres import PostgreSQLRuntime

    sales = qa.sources.PostgreSQL()
    orders = sales.table("orders", schema="public", order_by=["order_id"])
    suite = qa.Suite(
        "orders",
        dataset=orders,
        checks=[
            qa.rules.NotNull("amount"),
            qa.rules.Between("amount", 0, None),
        ],
    )
    result = qa.run(suite, runtime=PostgreSQLRuntime())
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

You can also pass a connection string with the settings that differ, such as
`qa.sources.PostgreSQL("postgresql://checks@127.0.0.1:5433/sales")`. The
settings it leaves out come from the environment.

### Pass the settings as parameters

1. Write a function that returns a new psycopg connection. In this example,
   `read_secret` stands for your secret store's client. Replace it with your
   own client, such as Vault or AWS Secrets Manager.
2. Pass the function to the source with `connect=`.

```python
import os

import psycopg


def read_secret(name: str) -> str:
    """Returns a secret. Replace it with your secret store's client."""
    return os.environ[name]


def connect_to_sales() -> psycopg.Connection:
    """Connects to the sales database with the password from the secret store."""
    return psycopg.connect(
        host="127.0.0.1",
        port=5433,
        dbname="sales",
        user="checks",
        password=read_secret("SALES_DB_PASSWORD"),
    )


sales = qa.sources.PostgreSQL(connect=connect_to_sales)
suite = qa.Suite(
    "orders",
    dataset=sales.table("orders", order_by=["order_id"]),
    checks=[qa.rules.NotNull("amount")],
)
result = qa.run(suite, runtime=PostgreSQLRuntime())
record = qa.report.to_json(result)
print(f"Run status:          {result.status.value}")
print(f"Source:              {result.source.name}")
print(f"Password in record:  {read_secret('SALES_DB_PASSWORD') in record}")
```

```text
Run status:          failed
Source:              postgres://sales/public/orders
Password in record:  False
```

Each run calls the function for a new connection, and closes the connection
when it ends.

### When the server refuses the password

If the server refuses the connection, `qa.run` does not raise an exception.
The run stops before the checks and records the reason.

```python
def connect_with_wrong_password() -> psycopg.Connection:
    """Connects with a password the server refuses."""
    return psycopg.connect(
        host="127.0.0.1",
        port=5433,
        dbname="sales",
        user="checks",
        password="not-the-password",
    )


sales = qa.sources.PostgreSQL(connect=connect_with_wrong_password)
suite = qa.Suite(
    "orders",
    dataset=sales.table("orders", order_by=["order_id"]),
    checks=[qa.rules.NotNull("amount")],
)
result = qa.run(suite, runtime=PostgreSQLRuntime())
print(f"Run status:    {result.status.value}")
print(f"Error:         {result.error.type.value}")
print(f"Message:       {result.error.message}")
print(f"Check status:  {result.checks[0].status.value}")
```

```text
Run status:    error
Error:         permission_denied
Message:       Could not read dataset 'public.orders': PostgreSQL refused the login (OperationalError). Check the user and password in the connection string, PGPASSWORD or ~/.pgpass. The full error is in the 'quollara' log. No check ran.
Check status:  not_run
```

## Check a daily partition

When a table grows by one partition for each day, check the rows of one day
as a delivery with `TablePartition`.

```python
from datetime import date

sales = qa.sources.PostgreSQL()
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
    result = qa.run(suite, runtime=PostgreSQLRuntime())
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

The result says which table the run read, how it held the read, and which
server it read from.

```python
read = runs[date(2026, 11, 13)].source
print(f"Source:          {read.name}")
print(f"Held as:         {read.consistency.value}")
print(f"Engine version:  {read.engine_version}")
print("Columns:")
for column in read.columns:
    print(f"  {column.column_name}: {column.data_type}")
```

```text
Source:          postgres://sales/public/orders
Held as:         transaction
Engine version:  17.6 (Debian 17.6-2.pgdg13+1)
Columns:
  order_id: int32
  order_date: date32[day]
  amount: decimal128(10, 2)
  status: string
```

The run holds the table with a lock that lets other sessions write rows, and
stops a truncate, rewrite or drop of the table until the run ends. Each
statement, and the connection itself, has a time limit of 60 seconds, which
`timeout=` changes. A unique `order_by` makes the failing rows you load the
same on every run of the same data. See [How a run holds its
read](../runtimes/held-read.md).

## Types and expressions

Supported types include Boolean, integers, floats, `numeric(p,s)` through
precision 38, text, varchar, UUID as text, bytea, date, time and timestamps.
JSON and JSONB permit presence checks. Captured JSONB uses PostgreSQL's
normalized spelling. Arrays, enums, fixed-width character and unconstrained
numeric are [unreadable](README.md#columns-quollara-cannot-read). Text
compares by Unicode code point. NaN counts as missing by default. If the
suite keeps NaN present, it equals NaN and sorts above other numbers. Exact
arithmetic overflow makes its row invalid. A regular expression requiring a
repeat above 255 returns `error`.
