# Spark

<!-- service: spark -->

`qa.sources.SparkDataFrame` checks a DataFrame in your Spark application,
with `SparkRuntime`: the checks run as Spark jobs, and only the failing rows
you ask for come to the driver. A run reads the DataFrame once into a
checkpoint, so every check sees the same rows, even if the files under it
change. Apache Spark 4.0 is supported, with a classic session. Spark Connect
and streaming DataFrames are not supported.

Install the extra for Spark, with pip or uv, if your platform does not
provide PySpark:

```bash
pip install "quollara[spark]"
uv add "quollara[spark]"
```

## Check a DataFrame

Your application owns the Spark session, and reads the data as it always
does: its readers, connector libraries, credentials and storage settings are
set in Spark. Quollara needs no settings of its own.

1. Read the data with your Spark session.
2. Give the DataFrame to `qa.sources.SparkDataFrame`, with a name for the
   results and a unique key in `order_by`.
3. Run the suite with `SparkRuntime`.

```python
from pathlib import Path

from pyspark.sql import SparkSession

import quollara as qa
from quollara.runtimes.spark import SparkRuntime

spark = SparkSession.builder.master("local[2]").getOrCreate()
folder = Path("orders").absolute()
frame = spark.read.parquet(str(folder))
orders = qa.sources.SparkDataFrame(frame, name="orders", order_by=["order_id"])
suite = qa.Suite(
    "orders",
    dataset=orders,
    checks=[
        qa.rules.NotNull("amount"),
        qa.rules.Between("amount", 0, None),
    ],
)
result = qa.run(suite, runtime=SparkRuntime())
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

Spark resolves a relative path from the folder where its application
started, so give it a full path or a URL, such as `s3a://`. The run makes its
checkpoint on the executors' disks, then computes every
check from it. The rows stay in Spark. To read fewer rows, select them with
the suite's `where=`. To bring fewer failing rows to the driver, set a limit
with `qa.FailingRows(limit=...)`.

## When Spark cannot read the data

A DataFrame reads its files when the run makes its checkpoint. If Spark cannot
read them then, `qa.run` does not raise an exception. The run stops before the
checks and records the reason. Here, a file was removed after the DataFrame
was made.

```python
Path("orders", "part-0.parquet").rename("part-0.parquet.removed")
refused = qa.run(
    qa.Suite(
        "orders",
        dataset=qa.sources.SparkDataFrame(frame, name="orders"),
        checks=[qa.rules.NotNull("amount")],
    ),
    runtime=SparkRuntime(),
)
Path("part-0.parquet.removed").rename(Path("orders", "part-0.parquet"))
print(f"Run status:    {refused.status.value}")
print(f"Error:         {refused.error.type.value}")
print(f"Message:       {refused.error.message}")
print(f"Check status:  {refused.checks[0].status.value}")
```

```text
Run status:    error
Error:         not_found
Message:       Could not read dataset 'orders': Spark could not find a file the DataFrame reads (FAILED_READ_FILE.FILE_NOT_EXIST). Recreate the DataFrame from the files as they are now. The full error is in the 'quollara' log. No check ran.
Check status:  not_run
```

## Check a daily partition

When a table grows by one partition for each day, check the rows of one day
as a delivery with `TablePartition`.

```python
from datetime import date

runs = {}
for day in (date(2026, 11, 13), date(2026, 11, 14)):
    frame = spark.read.parquet(str(folder))
    suite = qa.Suite(
        "orders",
        dataset=qa.sources.SparkDataFrame(frame, name="orders"),
        delivery=qa.Delivery(
            availability=qa.delivery.TablePartition(order_date=day)
        ),
        checks=[qa.rules.Between("amount", 0, None)],
    )
    result = qa.run(suite, runtime=SparkRuntime())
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

The result says which application read the DataFrame, how it held the read,
and the Spark jobs of the run.

```python
read = runs[date(2026, 11, 13)].source
application = read.details["application_id"]
print(f"Held as:            {read.consistency.value}")
print(f"From this session:  {application == spark.sparkContext.applicationId}")
jobs = runs[date(2026, 11, 13)].engine_jobs
print("Spark jobs:")
for step in ("read", "compute"):
    ids = [job.job_id for job in jobs if job.step.value == step]
    print(f"  {step}: {len(ids)}")
```

```text
Held as:            checkpoint
From this session:  True
Spark jobs:
  read: 2
  compute: 4
```

The source is named `spark://APPLICATION/orders`, with the ID of the Spark
application, and `read.details` also keeps the address of its Spark UI, where
each job can be found. Data as of is the time
the run made its checkpoint. The record also keeps the version of Spark. There
is no fingerprint of the rows: the checkpoint identifies them for the run. When
the run ends, it removes its checkpoint and the views it made, and leaves your
session open. A unique `order_by` makes the failing rows you load the same on
every run of the same data. See [How a run holds its
read](../runtimes/held-read.md).

## Types and expressions

Checks use the types of the DataFrame's schema. To check a column as another
type, select or cast it in your reader before you give the DataFrame to
Quollara. See [Find the engine's jobs of a
run](../runtimes/README.md#find-the-engines-jobs-of-a-run) to find a run's
Spark jobs in your platform.
