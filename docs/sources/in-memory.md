# Data in memory

`InMemory` presents data your Python job already holds to Polars. Use it to
check a frame before handing it to another task, or to try a data contract on a
small table.

## Column mappings

Run a uniqueness check on order IDs.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory({"order_id": [1, 2, 3]}, name="orders")
result = qa.run(
    qa.Suite("orders", dataset=orders, checks=[qa.rules.Unique("order_id")]),
    runtime=PolarsRuntime(),
)
print(f"Source kind:  {result.source.kind.value}")
print(f"Consistency:  {result.source.consistency.value}")
```

```text
Source kind:  in_memory
Consistency:  shared_memory
```

## Typed columns

Supply an Arrow type when a column contains only missing values.

```python
import pyarrow as pa

typed = qa.sources.InMemory(
    pa.table({"order_id": pa.array([None], pa.int64())})
)
run = qa.run(
    qa.Suite("orders", dataset=typed, checks=[qa.rules.NotNull("order_id")]),
    runtime=PolarsRuntime(),
)
print(f"Check status:  {run.checks[0].status.value}")
print(f"Fingerprint:   {run.source.fingerprint}")
```

```text
Check status:  failed
Fingerprint:   None
```

`InMemory` converts mappings and consumes a one-shot RecordBatchReader at
construction. It reuses an Arrow table. For other Arrow stream exporters it
holds the original object and converts it at read time. Reassigning your frame
variable leaves that reference intact.

Keep caller-owned buffers stable during the run. The data time records when the
run presented the table. The source records shared memory consistency and
supplies no fingerprint.
