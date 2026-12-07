# Snowflake

<!-- live -->
<!-- service: snowflake -->

`qa.sources.Snowflake` checks a table where it is, with `SnowflakeRuntime`:
the checks run as SQL in your warehouse, and only the failing rows you ask
for leave it. A run reads the table at one moment through Time Travel, so
every check sees the same rows while other jobs keep loading.

Install the extra for Snowflake, with pip or uv:

```bash
pip install "quollara[snowflake]"
uv add "quollara[snowflake]"
```

## Connect to Snowflake

Quollara connects with the Snowflake connector for Python, as the Snowflake
CLI does. The connection needs these settings.

| Setting | What it is | In `connections.toml` | `snowflake.connector.connect` parameter |
| --- | --- | --- | --- |
| Account | The account identifier, such as `myorg-myaccount`. | `account` | `account` |
| User | The user that reads the table. | `user` | `user` |
| Key | The private key of the user's key pair. | `authenticator = "SNOWFLAKE_JWT"` and `private_key_file` | `private_key` |
| Role | The role that has access to the table. | `role` | `role` |
| Warehouse | The warehouse that computes the checks. The run uses it, so it is billed while the checks run. | `warehouse` | `warehouse` |
| Database and schema | Where to find a table when the suite does not name them. | `database`, `schema` | `database`, `schema` |

The role needs `USAGE` on the warehouse, the database and the schema, and
`SELECT` on the table. Quollara takes no password or key of its own: it uses
the connection as the connector makes it.

You can provide these settings in two ways: use a named connection, or pass
them as parameters.

### Choose how to provide the settings

Use a named connection when the machine has a `connections.toml` file. Pass
the settings as parameters when a file does not apply: for example, when your
code reads the key from a secret store.

### Use a named connection

1. Add the connection to `~/.snowflake/connections.toml`, and let only its
   owner read the file.

    ```toml
    [analytics]
    account = "myorg-myaccount"
    user = "QUALITY_CHECKS"
    authenticator = "SNOWFLAKE_JWT"
    private_key_file = "/home/quality/.snowflake/quality_checks.p8"
    role = "QUALITY_CHECKS"
    warehouse = "QUALITY_WH"
    database = "QUOLLARA_TEST"
    schema = "CHECKS"
    ```

2. Run the suite with the name of the connection.

    ```python
    import quollara as qa
    from quollara.runtimes.snowflake import SnowflakeRuntime

    warehouse = qa.sources.Snowflake("analytics")
    trips = warehouse.table("GREEN_TRIPS")
    suite = qa.Suite(
        "green_taxi_trips",
        dataset=trips,
        checks=[
            qa.rules.NotNull("passenger_count"),
            qa.rules.Between("fare_amount", 0, None),
        ],
    )
    result = qa.run(suite, runtime=SnowflakeRuntime())
    print(f"Run status:  {result.status.value}")
    for check in result.checks:
        print(check.check_id)
        print(f"  Status:   {check.status.value}")
        print(f"  Message:  {check.message}")
    ```

    ```text
    Run status:  failed
    not_null:passenger_count
      Status:   failed
      Message:  3415 of 56551 rows are missing passenger_count
    between:fare_amount
      Status:   failed
      Message:  182 of 56551 values are below 0; values range from -70.0 to 1422.6
    ```

`qa.sources.Snowflake()` with no name uses the default connection: the one
that `SNOWFLAKE_DEFAULT_CONNECTION_NAME` or `default_connection_name` in
`config.toml` names. To keep `connections.toml` in another folder, set
`SNOWFLAKE_HOME` to that folder.

### Pass the settings as parameters

1. Write a function that returns a new connection. In this example,
   `read_secret` stands for your secret store's client. Replace it with your
   own client, such as Vault or AWS Secrets Manager.
2. Pass the function to the source with `connect=`.

```python
import os

import snowflake.connector
from cryptography.hazmat.primitives import serialization


def read_secret(name: str) -> str:
    """Returns a secret. Replace it with your secret store's client."""
    return os.environ[name]


def connect_to_snowflake() -> snowflake.connector.SnowflakeConnection:
    """Connects with the private key from the secret store."""
    key = serialization.load_pem_private_key(
        read_secret("SNOWFLAKE_PRIVATE_KEY").encode(),
        password=None,
    )
    return snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"],
        user=os.environ["SNOWFLAKE_USER"],
        private_key=key,
        role=os.environ["SNOWFLAKE_ROLE"],
        warehouse=os.environ["SNOWFLAKE_WAREHOUSE"],
        database=os.environ["SNOWFLAKE_DATABASE"],
        schema=os.environ["SNOWFLAKE_SCHEMA"],
    )


warehouse = qa.sources.Snowflake(connect=connect_to_snowflake)
suite = qa.Suite(
    "green_taxi_trips",
    dataset=warehouse.table("GREEN_TRIPS"),
    checks=[qa.rules.NotNull("passenger_count")],
)
result = qa.run(suite, runtime=SnowflakeRuntime())
record = qa.report.to_json(result)
print(f"Run status:     {result.status.value}")
print(f"Source:         {result.source.name}")
print(f"Key in record:  {read_secret('SNOWFLAKE_PRIVATE_KEY') in record}")
```

```text
Run status:     failed
Source:         snowflake://QUOLLARA_TEST/CHECKS/GREEN_TRIPS
Key in record:  False
```

Each run calls the function for a new connection, and closes the connection
when it ends.

### When Snowflake refuses the connection

If Snowflake refuses the connection, `qa.run` does not raise an exception.
The run stops before the checks and records the reason.

```python
def connect_as_unknown_user() -> snowflake.connector.SnowflakeConnection:
    """Connects as a user that does not exist."""
    key = serialization.load_pem_private_key(
        read_secret("SNOWFLAKE_PRIVATE_KEY").encode(),
        password=None,
    )
    return snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"],
        user="NOT_A_USER",
        private_key=key,
    )


warehouse = qa.sources.Snowflake(connect=connect_as_unknown_user)
suite = qa.Suite(
    "green_taxi_trips",
    dataset=warehouse.table("GREEN_TRIPS"),
    checks=[qa.rules.NotNull("passenger_count")],
)
refused = qa.run(suite, runtime=SnowflakeRuntime())
print(f"Run status:    {refused.status.value}")
print(f"Error:         {refused.error.type.value}")
print(f"Message:       {refused.error.message}")
print(f"Check status:  {refused.checks[0].status.value}")
```

```text
Run status:    error
Error:         permission_denied
Message:       Could not read dataset 'GREEN_TRIPS': Snowflake refused the key (390144). Grant access and run again. The full error is in the 'quollara' log. No check ran.
Check status:  not_run
```

## What the record keeps

The result says which table the run read, how it held the read, and the
query that pinned it. These are from the run with the settings passed as
parameters.

```python
read = result.source
print(f"Source:        {read.name}")
print(f"Held as:       {read.consistency.value}")
print(f"Data as of:    {read.data_as_of.isoformat()}")
print(f"Statement ID:  {read.details['statement']}")
print(f"Queries:       {len(result.engine_jobs)}")
```

```text
Source:        snowflake://QUOLLARA_TEST/CHECKS/GREEN_TRIPS
Held as:       time_travel
Data as of:    2026-12-07T00:42:26.462000+00:00
Statement ID:  01c8e66a-020a-5c31-0000-0013d0de9031
Queries:       8
```

The statement ID finds the pinning query in Snowflake's query history, and
`result.engine_jobs` lists the ID of every query of the run. The record also
keeps the version of Snowflake that computed the checks. Set a `QUERY_TAG` on
your connection to find a run's queries by tag. There is no fingerprint of
the rows: the pinned read identifies them.

## Tables, names and limits

Write names as Snowflake keeps them: a name created without quotes is kept
in capitals, such as `ORDERS`. Set `database=` and `schema=` on `table()` to
read a table outside the connection's defaults.

The run pins its read with its first query, and every later query reads the
table as it was then. The table needs Time Travel retention of at least one
day, and must be a table, not a view. Each statement has a time limit of 300
seconds, which `timeout=` changes. A delivery count and failing rows can add
queries; use the query history to see the cost of a run.

## Types and expressions

`NUMBER` with a scale reads as a decimal. A whole `NUMBER` must fit the
integer type it reads as. A time finer than a microsecond, or a number out
of range, makes its row invalid. `VARIANT`, `OBJECT` and `ARRAY` permit JSON
presence checks. `GEOGRAPHY` is
[unreadable](README.md#columns-quollara-cannot-read). Text compares by
Unicode code point. If the suite keeps NaN present, it sorts above other
numbers. A pattern that needs different multiline settings in one expression
returns `error`.
