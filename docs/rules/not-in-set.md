# NotInSet

`NotInSet(column, values)` checks that a column's values are none of the
forbidden ones. Over several columns, it checks that no row has a forbidden
combination. It suits values that stand in for missing or unknown data, such
as a placeholder email, a test account, or a location of `(0, 0)`.

## Example

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

stores = qa.sources.InMemory(
    {
        "email": ["a@example.org", "none@example.org", "c@example.org"],
        "latitude": [43.65, 45.5, 0.0],
        "longitude": [-79.38, -73.57, 0.0],
    },
    name="stores",
)
real_email = qa.rules.NotInSet("email", ["none@example.org"])
real_place = qa.rules.NotInSet(["latitude", "longitude"], [(0.0, 0.0)])
suite = qa.Suite("stores", dataset=stores, checks=[real_email, real_place])
qa.report.show(qa.run(suite, runtime=PolarsRuntime()))
```

<!-- excerpt -->
```text
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   not_in_set:email                                                66.67%       100%         1
         email is not 'none@example.org'. Rows missing email are
         skipped.
         1 of 3 values is forbidden
FAILED   not_in_set:latitude,longitude                                   66.67%       100%         1
         (latitude, longitude) is not (0.0, 0.0). Rows missing any
         of these values are skipped.
         1 of 3 rows is forbidden combinations
```

The second store has a placeholder email, and the third sits at `(0, 0)`. A
latitude of 0 alone is a real place on the equator; only the combination is a
placeholder.

## Missing values

A row where the column, or any of the columns, is missing is skipped, and
reported. `None` cannot be one of the forbidden values; to require a value,
add [`NotNull`](not-null.md).

## Options

The forbidden values are compared as the column stores them, and their order
does not change the check's version. `mostly=` tolerates a share of forbidden
values, and `where=` limits the check to some rows. The options every rule
shares are explained in [what every check shares](../checks.md).

## Failing rows

The failing rows are the rows whose value, or combination, is forbidden:

```python
failures = qa.FailingRows()
qa.run(suite, runtime=PolarsRuntime(), failing_rows=failures)
for row in failures.for_check(real_place).to_pylist():
    print(row)
```

```text
{'email': 'c@example.org', 'latitude': 0.0, 'longitude': 0.0}
```

[`InSet`](in-set.md) is the opposite rule, for values that must be among the
allowed ones.
