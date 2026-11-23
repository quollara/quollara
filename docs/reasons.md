# Reason codes

When a delivery step fails, its record says why twice: as a message, for
people, and as a reason code, for programs and analysis. A message can be
reworded from one version of Quollara to the next. A code keeps its meaning,
so failures can be counted and grouped over months without reading text,
such as "how often could the vendor's file not be read, and why".

A code is written `<subject>_<state>`, such as `file_missing`. It names what
was found, never the step, which has its own field, nor an engine, nor a value
from the data. The facts behind it, such as how many rows were uneven, are in
the step's `details`, under the keys listed here. A code means the same from
every adapter; the record says which adapter looked. In the tables, the
`reasons` table holds this catalogue, so a dashboard can show each code's
meaning without copying this page.

A step that passed, or was not decided, has no code. A future version may add
codes; a program reading records should treat an unknown code as its step's
failure.

## Why a step failed

### Is it there: `availability`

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

### Can it be read: `readable`

| Code | Meaning | Details |
| --- | --- | --- |
| `parquet_invalid` | the file is not valid Parquet |  |
| `zip_invalid` | the file is not a valid ZIP archive |  |
| `zip_member_missing` | the ZIP archive does not hold the member |  |
| `zip_member_ambiguous` | the ZIP archive holds several files, and the member names none of them alone | `members` |
| `zip_member_corrupt` | the ZIP member's bytes are damaged |  |
| `zip_member_incomplete` | the ZIP member is shorter than its stated size | `expected_bytes`, `received_bytes` |
| `files_columns_differ` | the delivery's files do not have the same columns | `file`, `first_file` |
| `layout_column_in_file` | a file has a column that the folder's layout also names | `file`, `column` |
| `data_invalid` | the data is not valid in its format | `encoding`, `rows`, `first_row`, `fields`, `expected_fields` |

A code names the kind of problem, and the message says which one it is. A
CSV is not valid in its format when it has no header row, when its text is not
valid in its encoding, when rows do not have the header's number of fields, or
when a quoted field is never closed or has text after its closing quote. The
`details` say where: `first_row` is the first row with the problem, counting
the header as row 1.

### Are its columns as expected: `expected_schema`

| Code | Meaning | Details |
| --- | --- | --- |
| `columns_differ` | the columns are not as expected |  |

### Does it hold enough rows: `rows`

| Code | Meaning | Details |
| --- | --- | --- |
| `rows_too_few` | fewer rows than expected | `rows`, `min_rows` |

## How the columns differed

When the expected schema fails, its reason is `columns_differ`, and each
difference is a row of `schema_mismatches`, with one of these kinds. The
kinds are not reasons of their own: they say how the columns differed, under
the one reason that they did. The `mismatch_kinds` table holds them.

| Kind | Meaning |
| --- | --- |
| `column_missing` | an expected column is not in the source |
| `column_extra` | the source has a column that is not expected |
| `column_type_differs` | a column's type is not the expected one |
| `column_values_invalid` | values of a column read from text are not of its expected type |
| `columns_out_of_order` | the columns are not in the expected order |

## What stopped a step or a check

A delivery step that was not decided, and a check that did not run, say what
stopped them in `stopped_by`: the delivery step that failed, one of
`availability`, `readable`, `expected_schema` and `rows`, or `run` when
the run stopped before them, such as on an error reading the data.
