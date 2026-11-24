# Data in memory

`qa.sources.InMemory` checks data you already hold in Python: a dict of
columns, a pyarrow table, or a DataFrame from any library that exports Arrow.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory({"order_id": [1, 2, 3]}, name="orders")
result = qa.run(
    qa.Suite("orders", dataset=orders, checks=[qa.rules.Unique("order_id")]),
    runtime=PolarsRuntime(),
)
print(result.source.kind.value, result.source.consistency.value)
```

```text
in_memory shared_memory
```

Each run converts your object to Arrow, without copying it where its layout
allows, and checks it with Polars. A dict's columns get the types Arrow infers
from their values; a column that holds only `None` has no type, so declare its
type by passing a pyarrow table instead.

The run shares your object's memory, so the record says its consistency is
`shared_memory`: the result holds only if nothing changes the object while the
run reads it. Data in memory has no fingerprint, and its time is when the run
read it.
