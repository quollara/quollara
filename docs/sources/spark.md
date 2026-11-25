# Spark DataFrames

`qa.sources.SparkDataFrame` checks a batch DataFrame in your own Spark
session, with `SparkRuntime`. Spark keeps its readers, connectors,
credentials, storage options and distributed execution; Quollara runs the
same checks as on every other runtime, inside that application.

<!-- skip: needs a caller-owned Spark session and input data -->
```python
import quollara as qa
from quollara.runtimes.spark import SparkRuntime

frame = spark.read.parquet("/data/orders")  # or any configured Spark reader
suite = qa.Suite(
    "orders",
    dataset=qa.sources.SparkDataFrame(frame, name="orders", order_by=["order_id"]),
    checks=[qa.rules.NotNull("order_id"), qa.rules.Between("amount", low=0)],
)
failures = qa.FailingRows(limit=100)
result = qa.run(suite, runtime=SparkRuntime(), failing_rows=failures)
qa.report.show(result)
```

Use a classic PySpark 4.0 session. Install `quollara[spark]` when your
environment does not already supply PySpark. Spark Connect and streaming
DataFrames are not supported.

The run keeps one materialized read of the DataFrame for its checks and its
failing rows, then releases it without stopping your session. The record's
consistency is `checkpoint`, and the read keeps whatever guarantees the
DataFrame's own source gives. Your rows stay in Spark; only the failing rows
you ask for are collected to the driver, so set a limit for large data.
`order_by` makes those rows the same, in the same order, on every run.
