# Spark

`SparkDataFrame` identifies a batch DataFrame in a classic PySpark session.
SparkRuntime materializes the selected read before computing checks or
collecting samples. Use the application’s own readers and credentials to check
a distributed feed without collecting its input on the driver.

## Connection

Use classic PySpark 4.0. Install `quollara[spark]` if the platform does not
supply PySpark. Spark Connect and streaming frames require a different input.

## Table and checks

Wrap a batch DataFrame from the application and run its checks.

<!-- skip: needs a caller-owned Spark session and input data -->
```python
import quollara as qa
from quollara.runtimes.spark import SparkRuntime

frame = spark.read.parquet("/data/orders")  # or any configured Spark reader
suite = qa.Suite(
    "orders",
    dataset=qa.sources.SparkDataFrame(
        frame,
        name="orders",
        order_by=["order_id"],
    ),
    checks=[qa.rules.NotNull("order_id"), qa.rules.Between("amount", low=0)],
)
failures = qa.FailingRows(limit=100)
result = qa.run(suite, runtime=SparkRuntime(), failing_rows=failures)
qa.report.show(result)
```

## Read evidence

Inspect `result.source.consistency`, the source details and
`result.engine_jobs` for the checkpoint, application and job IDs.

The record identifies the checkpoint and the Spark application. The underlying
reader determines the guarantees while the checkpoint is made. Quollara cleans
up run-owned resources and keeps the application session open. Use a suite
selection to narrow the read and a failing-row limit to bound transfer to the
driver. A unique ordering key makes limited samples repeatable on the same
data. Ties can change their relative order.

## Types and expressions

Checks use the types of the DataFrame's schema. Select or cast fields in the
application's reader when a feed needs a different representation. See
[Pipelines](../pipelines.md) for engine job attribution.
