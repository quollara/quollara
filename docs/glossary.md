# Glossary

A suite names the dataset and declares its checks. A source identifies the
input, and a runtime holds the read. Delivery steps can stop the run before it
checks the rows. The result and its record identify what happened.

For a monthly feed, find the suite and delivery key in the record, then the run
ID for one attempt. Follow that run ID into the check results to find the
outcome of a specific requirement.

## Terms and record fields

| Term | Meaning |
| --- | --- |
| Availability | The delivery step that determines whether the declared file, folder, table or partition is there under the adapter's criteria. |
| Check | A rule applied to specified columns or a condition, with its options. |
| Check ID | The identifier of a check within its suite, derived or set by `name=`. |
| Check version | The hash of the check definition, including its rule revision and relevant missing markers. |
| Clean up | End the held read and dispose of run-owned resources. |
| Completeness | The presence of required data, measured for an explicit population of deliveries, rows or values. |
| Condition | An expression that can be true, false or missing for a row. |
| Consistency | The recorded mechanism that held the read, with the guarantees of that source. |
| Data contract | The producer and consumer's agreement on requirements such as columns, availability or valid values. |
| Data version | The source-derived identifier of a whole delivery, when one is available. Interpret it with its fingerprint coverage. |
| Dataset | The data a suite checks, such as orders or monthly trips. |
| Declared column type | The type a reader assigns to a source column, including a CSV column read from text. |
| Delivery | The batch expected for one occasion, such as January's file or a day's partition. |
| Delivery declaration | The requirements in `qa.Delivery` for finding, reading and checking a delivery. |
| Delivery key | The text made from a delivery's named values, such as `month=2026-01-01` or `region="north"`, with text quoted. Reruns of one delivery share it. |
| Delivery version | The hash of the delivery declaration, excluding this run's parameter values. |
| Engine job | Work for which an engine adapter recorded a job or query ID and run step. |
| ERROR | A check could not decide or a run operation failed. A decided check can retain its own outcome. |
| Excluded row | A row outside the selection for the run or check. |
| Expected schema | The agreed column names, types and order, including the policy for extra columns. |
| FAILED | A check with error severity or a delivery step missed its requirement. |
| Failing rows | Rows that violate a check's row condition, available through a separate capture view when requested. |
| Fingerprint | The identifier of the data read from a file or a folder's files, a table version or metadata, described by its kind and coverage. |
| Format | The representation of a file's contents, such as CSV or Parquet. |
| Format reader | The object that reads a local payload in a given format, such as CSV or Parquet. |
| Invalid row | A row on which a required expression or conversion failed for this check. |
| Layout | The rule for deriving typed partition columns from relative file or folder names. |
| Minimum row count | The minimum number of rows the selected delivery must contain. |
| Missing marker | A declared kind or column-specific value that represents missing data. |
| Missing value | No value, or a value the suite treats as missing in that column. By default NaN also counts. |
| NOT_RUN | A check or declared step was left undecided because an earlier step or the run stopped it. |
| Observation time | When the run looked for this delivery, recorded in `delivery_looked_at`. |
| Observed schema | The columns and types a completed read presents to checks. |
| Outcome | The recorded status of a check, delivery step, delivery or run. Name which one when a sentence could mean two. |
| Partition | The files or table rows selected by the delivery's named values. |
| PASSED | The applicable requirement was met, including a built-in row check with nothing to judge. |
| Passing-share threshold | The minimum passing share required by `mostly`. |
| Readability | The delivery step that determines whether the source data can be read. |
| Reason code | A stable identifier for the type of issue that failed a delivery step. |
| Record | The JSON-compatible evidence from one run, ready for the caller to save. |
| Report | A human-readable presentation of a result or decoded record. |
| Result | The `RunResult` returned in Python, including outcomes, source evidence, warnings and errors. |
| Row selection | The rows a suite or check selects with `where=`, including the documented handling of invalid inputs. |
| Rule | A type of requirement and the computation and decision that define it. |
| Run | One execution attempt of a suite, identified by its own run ID. |
| Runtime | The implementation that holds the read and computes the measures requested by the checks. |
| Schema check | The optional delivery step that compares the observed columns with the expected schema. |
| Schema mismatch | One recorded difference between the expected schema and observed data. |
| Service-level objective (SLO) | A team's target for a defined measure over a defined period, such as the share of scheduled deliveries observed usable by their deadline. |
| Severity | The effect of a check violation, either a failure or a warning outcome. |
| Skipped row | A row to which the check applies but which the rule leaves unjudged, usually because a required value is missing. |
| Slice | The recorded column/value mapping for a simple suite or partition selection, when one can be derived. |
| Source | The declaration that identifies the dataset and how a runtime can access it. |
| Store | The adapter that resolves a storage URI to a filesystem and path for `File` or `Folder`. |
| Suite | A named declaration for one dataset, its checks and any delivery requirements. |
| Suite version | The hash of the collection of check IDs and versions. |
| Timeliness | Whether the chosen observation or receipt meets the team's due time. |
| WARNED | A warning-severity check missed its requirement. A run whose worst status is WARNED has `passed=True`. |
| Write time | The modification time the source reports, when known. |
