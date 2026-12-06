# Concepts

A suite connects a dataset to the requirements it must meet. Running the suite
produces evidence a data owner can use to accept a delivery or investigate it.

A runtime holds the input through the checks and any requested row capture. The
source determines how it holds that input. A delivery failure can stop all row
checks. An error in one check can leave other checks with decided outcomes.

```mermaid
flowchart LR
    S["Suite and source"] --> H["Acquire input and decide any delivery steps"]
    H -->|requirements met| C["Compute and decide checks"]
    C --> F["Collect requested rows"]
    H -->|delivery stopped| E["Clean up"]
    F --> E
    E --> R["Result"]
    R --> J["Save a record"]
```

## A check and its result

Run a presence check on order IDs.

Use a nonempty string for the suite name. It identifies the dataset’s checks in
reports and saved records.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory({"order_id": [101, 102]}, name="orders")
required_id = qa.rules.NotNull("order_id")
suite = qa.Suite("orders", dataset=orders, checks=[required_id])
result = qa.run(suite, runtime=PolarsRuntime())
print(required_id.check_id, result.check(required_id).status)
```

```text
not_null:order_id passed
```

## Independent outcomes

Add a check for a field the source does not supply.

```python
suite = qa.Suite(
    "orders",
    dataset=orders,
    checks=[required_id, qa.rules.NotNull("customer")],
)
record = qa.run(suite, runtime=PolarsRuntime()).to_dict()
for check in record["checks"]:
    print(check["check_id"], check["status"])
```

```text
not_null:order_id passed
not_null:customer error
```

The check ID follows a requirement from its declaration into the record. Use
the error details to distinguish a missing column from a missing value.

[Sources](sources/README.md) describes each read guarantee. [Testing
checks](testing.md) explains the accuracy bound for a mean. Use the
[glossary](glossary.md) for the fields and outcomes along this path.
