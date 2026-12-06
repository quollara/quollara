# Reason codes

A reason code identifies the type of issue that failed a delivery step. The
message explains the occurrence, and details hold the available structured
facts. A result attaches the code to the failed step. Its record carries it
into delivery_steps, so a team can route incidents without matching message
text.

## Missing input

Look up a required local file and inspect the stopped check.

```python
import quollara as qa
from quollara.runtimes.polars import PolarsRuntime

from pathlib import Path

path = Path("prices.csv")
suite = qa.Suite(
    "prices",
    dataset=qa.sources.File(path),
    checks=[qa.rules.NotNull("price")],
    delivery=qa.Delivery(availability=qa.delivery.File()),
)
missing = qa.run(suite, runtime=PolarsRuntime())
step = missing.delivery.availability
print(f"Availability:      {step.status.value}")
print(f"Reason:            {step.reason}")
print(f"Check stopped by:  {missing.checks[0].stopped_by}")
```

```text
Availability:      failed
Reason:            file_missing
Check stopped by:  availability
```

## Unreadable input

Run the same declaration against a malformed CSV file.

```python
path.write_text("id,price\n1,10,extra\n", encoding="utf-8")
broken = qa.run(suite, runtime=PolarsRuntime())
step = broken.delivery.readable
print(f"Readable:  {step.status.value}")
print(f"Reason:    {step.reason}")
print("Details:")
for name, value in step.details.items():
    print(f"  {name}: {value}")
```

```text
Readable:  failed
Reason:    data_invalid
Details:
  rows: 1
  first_row: 2
  fields: 3
  expected_fields: 2
```

## Reason lookup

Join the failed step to its catalogue entry.

```python
tables = qa.records.to_tables([missing.to_dict(), broken.to_dict()])
steps = tables["delivery_steps"].select(["step", "reason"])
catalogue = tables["reasons"].select(["step", "code", "meaning"])
failed_steps = steps.filter(steps.column("reason").is_valid())
issues = failed_steps.join(
    catalogue,
    keys=["step", "reason"],
    right_keys=["step", "code"],
    join_type="left outer",
)
for issue in issues.sort_by("step").to_pylist():
    print(f"{issue['step']}: {issue['reason']}")
    print(f"  Meaning:  {issue['meaning']}")
```

```text
availability: file_missing
  Meaning:  no file at the place
readable: data_invalid
  Meaning:  the data is not valid in its format
```

Use `step` with the code when grouping findings. Passed and undecided steps
have no reason code. If a custom adapter returns an unfamiliar reason, keep its
step, status, message and details. A catalogue entry may be absent. Use a left
join to retain such findings. For operational errors inspect the run error and
its step. [Results](results.md) describes run errors.

## Availability

| Code | Meaning | Details |
| --- | --- | --- |
| `file_missing` | no file at the place |  |
| `path_not_file` | something is at the place, but not a file |  |
| `file_too_old` | the file was last written before the time given | `modified_at`, `since` |
| `folder_missing` | no folder at the place |  |
| `folder_empty` | the folder holds no files |  |
| `files_missing` | no file in the folder is for these values |  |
| `table_missing` | no table or view by that name |  |
| `rows_missing` | the table has no rows with these values |  |

A uniquely identified missing member can give file_missing. A basename pattern
with no matches can give files_missing even without partition values. A
reported write time before the `FileChangedSince` cutoff can give file_too_old.
Use the times in the step’s details when available.

## Readability

| Code | Meaning | Details |
| --- | --- | --- |
| `zip_member_missing` | the ZIP archive does not hold the member |  |
| `zip_member_ambiguous` | the ZIP archive holds several files, and the member names none of them alone | `members` |
| `zip_member_corrupt` | the ZIP member's bytes are damaged |  |
| `zip_member_incomplete` | the ZIP member is shorter than its stated size | `expected_bytes`, `received_bytes` |
| `files_columns_mismatch` | the delivery's files do not have the same columns | `file`, `first_file` |
| `layout_column_in_file` | a file has a column that the folder's layout also names | `file`, `column` |
| `data_invalid` | the data is not valid in its format | `encoding`, `rows`, `first_row`, `fields`, `expected_fields` |

Malformed stored bytes and an interrupted network transfer have different
evidence. Read the error step when an operation prevented a delivery decision.
The detail keys are optional. CSV row numbers count the header as row one.

## Schema

| Code | Meaning | Details |
| --- | --- | --- |
| `columns_mismatch` | the columns are not as expected |  |

Inspect schema_mismatches for the affected field, expected and observed type or
invalid-value counts. Join its kind to mismatch_kinds for the meaning.

| Kind | Meaning |
| --- | --- |
| `column_missing` | an expected column is not in the source |
| `column_extra` | the source has a column that is not expected |
| `column_type_mismatch` | a column's type is not the expected one |
| `column_values_invalid` | values of a column read from text are not of its expected type |
| `columns_out_of_order` | the columns are not in the expected order |

## Minimum row count

| Code | Meaning | Details |
| --- | --- | --- |
| `rows_too_few` | fewer rows than expected | `rows`, `min_rows` |

A later step or check records NOT_RUN and `stopped_by` when an earlier
requirement fails. The value names availability, readable, expected_schema or
rows. If a run operation stopped it, `stopped_by` is run. See
[Deliveries](deliveries/README.md#the-steps-of-a-delivery) for the order of
the steps.
