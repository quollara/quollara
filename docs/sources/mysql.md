# MySQL

<!-- live -->
<!-- service: mysql -->

`qa.sources.MySQL` checks a table where it is, with `MySQLRuntime`: the
checks run as SQL in the server, and only the failing rows you ask for leave
it. A run reads the table in one read-only transaction with a consistent
snapshot, so every check sees the same rows while other sessions keep
writing. MySQL 8.0.17 or later is supported, and 8.4 is tested. MariaDB is
not supported.

Install the extra for MySQL, with pip or uv:

```bash
pip install "quollara[mysql]"
uv add "quollara[mysql]"
```

## Connect to MySQL

Quollara connects with PyMySQL, as the `mysql` client does. The connection
needs these settings.

| Setting | What it is | In `~/.my.cnf`, section `[client]` | `pymysql.connect` parameter |
| --- | --- | --- | --- |
| Host | The address of the server. | `host` | `host` |
| Port | The port of the server, 3306 by default. | `port` | `port` |
| User | The user that reads the table. | `user` | `user` |
| Password | The password of the user. | `password` | `password` |
| TLS | The certificate authority that signed the server's certificate. The certificate must name the host you connect to. | `ssl-ca` | `ssl_ca`, with `ssl_verify_cert=True` and `ssl_verify_identity=True` |

With `ssl-ca` in the option file, the connection is encrypted and the
server's certificate is verified. As parameters, `ssl_ca` alone encrypts the
connection but does not verify the certificate: also pass
`ssl_verify_cert=True` and `ssl_verify_identity=True`.

The database is not a connection setting: name it with `database=` when you
select the table. The user needs `SELECT` on the table. Quollara never records
the connection settings, and never shows them in an error.

You can provide these settings in two ways: use the option file of the
machine, or pass them as parameters.

### Choose how to provide the settings

Use the option file when the machine has a `~/.my.cnf` for the server. Pass
the settings as parameters when the option file does not apply: for example,
when your code reads the password from a secret store, or when one job reads
from more than one server.

### Use the option file

1. Put the settings in the `[client]` section of `~/.my.cnf`, and let only
   its owner read the file.

    ```ini
    [client]
    host = 127.0.0.1
    port = 3307
    user = checks
    password = ...
    ```

2. Run the suite. `qa.sources.MySQL()` with no arguments reads the option
   file.

    ```python
    import quollara as qa
    from quollara.runtimes.mysql import MySQLRuntime

    sales = qa.sources.MySQL()
    orders = sales.table("orders", database="sales", order_by=["order_id"])
    suite = qa.Suite(
        "orders",
        dataset=orders,
        checks=[
            qa.rules.NotNull("amount"),
            qa.rules.Between("amount", 0, None),
        ],
    )
    result = qa.run(suite, runtime=MySQLRuntime())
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

You can also pass a URL with the settings that differ, such as
`qa.sources.MySQL("mysql://checks@127.0.0.1:3307/sales")`. Its path names the
database. The settings it leaves out come from the option file.

### Pass the settings as parameters

1. Write a function that returns a new PyMySQL connection. In this example,
   `read_secret` stands for your secret store's client. Replace it with your
   own client, such as Vault or AWS Secrets Manager.
2. Pass the function to the source with `connect=`.

```python
import os

import pymysql


def read_secret(name: str) -> str:
    """Returns a secret. Replace it with your secret store's client."""
    return os.environ[name]


def connect_to_sales() -> pymysql.Connection:
    """Connects to the sales server with the password from the secret store."""
    return pymysql.connect(
        host="127.0.0.1",
        port=3307,
        user="checks",
        password=read_secret("SALES_DB_PASSWORD"),
    )


sales = qa.sources.MySQL(connect=connect_to_sales)
suite = qa.Suite(
    "orders",
    dataset=sales.table("orders", database="sales", order_by=["order_id"]),
    checks=[qa.rules.NotNull("amount")],
)
result = qa.run(suite, runtime=MySQLRuntime())
record = qa.report.to_json(result)
print(f"Run status:          {result.status.value}")
print(f"Source:              {result.source.name}")
print(f"Password in record:  {read_secret('SALES_DB_PASSWORD') in record}")
```

```text
Run status:          failed
Source:              mysql://sales/orders
Password in record:  False
```

Each run calls the function for a new connection, and closes the connection
when it ends.

### When the server refuses the password

If the server refuses the connection, `qa.run` does not raise an exception.
The run stops before the checks and records the reason.

```python
def connect_with_wrong_password() -> pymysql.Connection:
    """Connects with a password the server refuses."""
    return pymysql.connect(
        host="127.0.0.1",
        port=3307,
        user="checks",
        password="not-the-password",
    )


sales = qa.sources.MySQL(connect=connect_with_wrong_password)
suite = qa.Suite(
    "orders",
    dataset=sales.table("orders", database="sales", order_by=["order_id"]),
    checks=[qa.rules.NotNull("amount")],
)
refused = qa.run(suite, runtime=MySQLRuntime())
print(f"Run status:    {refused.status.value}")
print(f"Error:         {refused.error.type.value}")
print(f"Message:       {refused.error.message}")
print(f"Check status:  {refused.checks[0].status.value}")
```

```text
Run status:    error
Error:         permission_denied
Message:       Could not read dataset 'sales.orders': MySQL refused the login (1045). Check the user and password in the URL or in ~/.my.cnf. The full error is in the 'quollara' log. No check ran.
Check status:  not_run
```

## Check a daily partition

When a table grows by one partition for each day, check the rows of one day
as a delivery with `TablePartition`.

```python
from datetime import date

sales = qa.sources.MySQL()
runs = {}
for day in (date(2026, 11, 13), date(2026, 11, 14)):
    suite = qa.Suite(
        "orders",
        dataset=sales.table("orders", database="sales", order_by=["order_id"]),
        delivery=qa.Delivery(
            availability=qa.delivery.TablePartition(order_date=day)
        ),
        checks=[qa.rules.Between("amount", 0, None)],
    )
    result = qa.run(suite, runtime=MySQLRuntime())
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
Source:   mysql://sales/orders
Held as:  transaction
Columns:
  order_id: int32
  order_date: date32[day]
  amount: decimal128(10, 2)
  status: string
```

The record also keeps the version of MySQL that computed the checks. A
consistent snapshot holds only for InnoDB tables: the run checks that a table
uses InnoDB. A view is read in the same transaction, but the run does not
check the storage engine of the tables behind it, so check them yourself. A
lock on the table's definition stops it from changing until the run ends.
Each statement, and the connection itself, has a time limit of 60 seconds,
which `timeout=` changes. A unique `order_by` makes the failing rows you load
the same on every run of the same data. See [How a run holds its
read](../runtimes/held-read.md).

## Types and expressions

Unsigned integers widen to the next signed width where one exists.
`TINYINT(1)` is an integer. `BIGINT UNSIGNED`, `TIME`, `YEAR`, `ENUM`, `SET`
and `BIT` are [unreadable](README.md#columns-quollara-cannot-read). Decimals
through precision 38, binary, text, dates, `DATETIME` and `TIMESTAMP` (in
UTC) are read. JSON permits presence checks. Text comparison includes
trailing spaces and compares Unicode code points. Exact arithmetic overflow
makes its row invalid. MySQL cannot represent NaN or infinity, so a check
that requires an infinite result returns `error`.
