# Suites

A suite is the declaration of what to check in one dataset. It names the
dataset, gives its source, and lists its checks. It can also hold the
delivery the data must arrive as, the rows to check, and what counts as a
missing value. `qa.run` takes a suite and checks the data against it.

The suite is the part your team reviews. It holds every requirement for a
dataset in one place, and it has a version, so each run record says which
set of requirements the data was checked against.

## Declare a suite

Create a suite with a name, the dataset to check and a list of checks. This
suite checks the orders in memory against three requirements.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

orders = qa.sources.InMemory(
    {
        "order_id": [1, 2, 3, None],
        "quantity": [5, 2, 250, 1],
        "status": ["new", "paid", "lost", "paid"],
    },
    name="orders",
)
suite = qa.Suite(
    "orders",
    dataset=orders,
    checks=[
        qa.rules.NotNull("order_id"),
        qa.rules.Between("quantity", 1, 100),
        qa.rules.InSet("status", ["new", "paid", "shipped"]),
    ],
)
for check in suite.checks:
    print(check.check_id)
    print(f"  {check.describe()}")
```

```text
not_null:order_id
  order_id has no missing values
between:quantity
  quantity is between 1 and 100. Rows missing quantity are skipped.
in_set:status
  status is one of 'new', 'paid', 'shipped'. Rows missing status are skipped.
```

Each check has an ID, made from its rule and its columns. Each check also
says in words what it requires. Read these sentences with the data owner
before the suite goes live: they are what the checks compute.

## What a suite holds

| Argument | What it is | Read more |
| --- | --- | --- |
| `name` | The suite's name. Results, reports and records use it. | |
| `dataset` | The data to check, as a source. | [Sources](../sources/README.md) |
| `checks` | The requirements, as a list of checks. | [Rules](../rules/README.md), [Check options](../checks.md) |
| `delivery` | Optional. The contract the data must arrive as: the file or partition, its columns and its minimum row count. | [Deliveries](../deliveries/README.md) |
| `where` | Optional. A condition that selects the rows to check, such as today's rows. | [Select rows](../conditions/select-rows.md) |
| `missing` | Optional. What counts as a missing value besides no value, such as `"N/A"`. | [Check options](../checks.md#what-counts-as-missing) |

A suite with a `delivery` takes its rows from the delivery, so it cannot also
have a `where`.

## Find mistakes before a run

Quollara validates a suite when you create it. A mistake, such as two checks
with the same ID, fails at once, before any data is read.

```python
try:
    qa.Suite(
        "orders",
        dataset=orders,
        checks=[
            qa.rules.Between("quantity", 1, 100),
            qa.rules.Between("quantity", 1, 1000),
        ],
    )
except qa.SuiteDefinitionError as error:
    print(f"Refused:  {error}")
```

```text
Refused:  duplicate check ID 'between:quantity' (checks[0] and checks[1]); give one of them a name=
```

Give one of the checks a name to make its ID different:

```python
limits = qa.Suite(
    "orders",
    dataset=orders,
    checks=[
        qa.rules.Between("quantity", 1, 100),
        qa.rules.Between("quantity", 1, 1000, name="quantity_hard_limit"),
    ],
)
print(f"Check IDs:  {', '.join(check.check_id for check in limits.checks)}")
```

```text
Check IDs:  between:quantity, quantity_hard_limit
```

## Know which requirements a run used

A suite's version is made from the IDs and definitions of its checks. Two
runs with the same requirements have the same suite version. A changed
requirement, such as a new limit, gives a new version, so you can tell
results from before and after the change apart.

```python
def suite_version(high: int) -> str:
    """Runs the orders suite with an upper limit, and returns its version.

    Args:
        high: The largest quantity the suite allows.

    Returns:
        The suite version the run records.
    """
    suite = qa.Suite(
        "orders",
        dataset=orders,
        checks=[qa.rules.Between("quantity", 1, high)],
    )
    return qa.run(suite, runtime=PolarsRuntime()).suite_version


first, again, changed = (
    suite_version(100),
    suite_version(100),
    suite_version(300),
)
print(f"Same requirements, same version:  {first == again}")
print(f"Changed limit, same version:      {first == changed}")
```

```text
Same requirements, same version:  True
Changed limit, same version:      False
```

The record of each run keeps the suite version and every check's
definition. See [Run records](../records.md).

## Next steps

- [Run a suite](run.md) to check the data, and read what the run gives back.
- [Choose a rule](../rules/README.md) for each requirement.
- [Check a delivery](../deliveries/README.md) before its rows.
