# Snowflake

Snowflake.table identifies a native table for SnowflakeRuntime. The adapter pins a statement and checks the table at that statement.
Use the read to reconcile a load with its data contract while other jobs continue writing.

## Connection

Install `quollara[snowflake]`. Use a named connection from connections.toml or a factory that opens a fresh connection with a warehouse.

## Table and checks

Select the input and run the checks with its matching runtime.

<!-- skip: needs a Snowflake account -->
```python
import quollara as qa
from quollara.runtimes.snowflake import SnowflakeRuntime

warehouse = qa.sources.Snowflake("analytics")
suite = qa.Suite(
    "orders",
    dataset=warehouse.table(
        "ORDERS",
        database="SALES",
        schema="RAW",
        order_by=["ID"],
    ),
    checks=[qa.rules.NotNull("ID"), qa.rules.Between("AMOUNT", 0, None)],
)
result = qa.run(
    suite,
    runtime=SnowflakeRuntime(),
    failing_rows=qa.FailingRows(limit=100),
)
qa.report.show(result)
```

## Read evidence

Inspect source details for the pinned statement ID and engine jobs for query IDs. The read has no row fingerprint. Use a unique key to order samples.

Use the stored identifier case for database, schema, table and column names. A role needs USAGE on the warehouse, database and schema and SELECT on the table.
Set `database=` and `schema=` to override the connection defaults. Quollara closes its connection. The statement timeout defaults to 300 seconds.

After setup and catalog lookup, a whole-table count pins the read. Later checks use the requested selection at that statement.
The table needs Time Travel retention of at least one day. A hidden table can appear missing to the role. Views cannot supply this native-table read.
Guarded types, delivery counts and row capture can add queries. Use query history and measured warehouse usage to investigate cost.

## Types and expressions

NUMBER with scale maps to decimal. Whole NUMBER values must fit the mapped integer type.
Finer-than-microsecond times and out-of-range numbers can make individual rows invalid. A guarded value that cannot transfer can appear missing in the captured row.
VARIANT, OBJECT and ARRAY permit JSON presence checks. GEOGRAPHY is an [unreadable type](README.md#columns-quollara-cannot-read).
Text compares by Unicode code point. With NaN treated as present, it sorts above other numbers. The default missing policy skips or counts it according to the rule.
Snowflake can apply multiline anchors to an entire pattern. A pattern requiring different multiline settings within the same expression returns ERROR.
