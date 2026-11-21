# Changelog

## Unreleased

- What counts as missing is declared once, on the suite, and every check
  agrees about a row. By default a value is missing when there is none or
  when it is not a number, a floating-point NaN, so a report only ever says
  "missing", and its Data section says what counted. `missing=[]` makes a
  NaN a value, which a message then names in words ("it is not a number;
  the numbers range from 87.4 to 101.25"). `qa.Missing([qa.NAN],
  price=[qa.NAN, -999], status=["N/A"])` adds a team's own markers: kinds
  (`qa.NAN`, `qa.EMPTY`) for every column, values for the columns named. A
  marker its column cannot hold makes that column's checks an `ERROR`; one
  for a column the data lacks is a warning. Conditions see the same, and
  each check's definition records what is missing in the columns it reads,
  so its version changes with it. The record keeps it in `run.missing`.
- Removed `Csv(null_values=)`, and `null_values=` on sources: a CSV's empty
  field still has no value, and other markers are the suite's, for every
  source; a marker in a declared column is compared with the text before it
  is read. Removed `nan_is_missing=` from `NotNull`, `Absent`, `is_null()`
  and `is_not_null()`.
- Reports show a delivery one fact per line: each step's status alone, such
  as "Expected schema  FAILED", then its reason code, then what was found,
  with each schema mismatch on a line of its own; each file's location,
  size, modified time and SHA-256 on lines of their own; and the rows held
  and expected. The summary says the delivery's status, and the delivery
  section says why.
- A check's message counts in the right number: "1 of 3 values is outside
  [0, 10]", "1 of 4 rows is missing x", "1 of 50 values does not match",
  where it said "are", "do" or "match" for one.
- The run record is settled as the model for analysis. A record is a header
  and lists of lines, each a table row once split. `run` holds the source's
  facts under `source_` and the delivery's under `delivery_`, with
  `delivery_key`, such as `file_date=2026-11-12`, naming which delivery a
  run checked, so a rerun shares its first run's key. The lines are
  `delivery_steps`, each with its statement, reason code and what stopped
  it; `source_files`, each file of the source with its size, modified time
  and SHA-256, so the same content sent again is recognized;
  `source_columns`, every column the run read; and `schema_mismatches`,
  each difference from the expected columns with its kind, column, expected
  and observed type, and counts. `check_definitions` (was `definitions`)
  and `delivery_definition` hold what was declared; `delivery_version` is
  the SHA-256 of `delivery_definition`. The `delivery` object is gone.
- `qa.records.to_tables()` returns the model: `runs`; the facts
  `delivery_steps`, `check_results`, `source_files`, `source_columns`,
  `schema_mismatches`, `warnings` and `engine_jobs`, each carrying its
  run's `run_id`, `suite`, `delivery_key` and `started_at`; the dimensions
  `check_definitions`, `check_columns`, `delivery_definitions` and
  `expected_columns`; and the catalogues `reasons` and `mismatch_kinds`.
  The `deliveries` table is gone. An error is flattened into `error_`
  columns, and `source_details` is JSON text, as every map.
- A check that did not run says what stopped it, in `stopped_by`: the
  delivery step that failed, or `run`.
- Results: `DeliveryStep`, `DeliveryDefinition`, `SchemaMismatch` and
  `SourceFile` replace `Expectation`, `SchemaResult` and `Found`.
  `DeliveryResult` has its steps, its `definition`, `key`, `failed_step`
  and `schema_mismatches`; its files are `result.source.files` and its
  columns `result.source.columns`. `Column` is `column_name`,
  `ordinal_position` and `data_type`. `Schema.differences()` is
  `Schema.mismatches()`, and `Delivery.describe()` is
  `Delivery.statements()`. A delivery found but not read keeps its source:
  where the run looked and the files it found, with `source.read` false.
- Messages say "expected" where they said "agreed": "the delivery is not as
  expected", "holds 0 rows; at least 1 row expected". The expected schema's
  statement names its first five columns, then how many more.
- A folder's `source.details` no longer counts its files; `source.files`
  lists them.
- New pages: [analysing records](docs/analysis.md), and
  [reason codes](docs/reasons.md).
- Regular expressions on every engine with one meaning. A pattern is parsed
  once and written in each engine's own regex syntax, so that `$` is only
  the end of the text, `.` never a newline, and every escape one character,
  wherever the check runs. `Matches`, `NotMatches` and `.matches()` now run
  on PostgreSQL, MySQL and Snowflake; Spark, Trino and BigQuery use the same
  translation. The default runtime too: a brace that starts no repeat, as in
  `a{x}`, was refused by Polars and is now a character, as the pattern
  means. SQL Server 2019 and 2022 have no regular expressions, and stay an
  `ERROR`. Snowflake refuses a pattern whose `m` flag covers only some of
  its anchors, and PostgreSQL one that repeats a part more than 255 times.
- Snowflake: `qa.sources.Snowflake` and `SnowflakeRuntime`
  (`quollara[snowflake]`) check tables inside Snowflake. A run pins one
  moment through Time Travel: its first query counts the rows, and every
  query after reads the table `AT(STATEMENT => ...)` it, so loads meanwhile
  are not seen; the record keeps that moment as the data's time. Views and
  tables without Time Travel are refused, saying why. It connects as the
  Snowflake CLI does, from `~/.snowflake/connections.toml`, or through
  `connect=`. A whole number beyond Int64 in a `NUMBER(38,0)`, or a time
  past the microsecond, makes its row invalid rather than changing its
  value. Regular expressions are not supported.
- The SQL compiler quotes its result columns, so an engine that folds
  names to capitals, as Snowflake does, keeps them.
- MySQL: `qa.sources.MySQL` and `MySQLRuntime` (`quollara[mysql]`, MySQL
  8.0.17 or newer, 8.4 tested) check InnoDB tables and views inside the
  database, in one read-only consistent-snapshot transaction whose metadata
  lock keeps the table from changing under the run. It connects with a
  `mysql://` URL and `~/.my.cnf`, or through `connect=`. Text compares by
  code point whatever the collation; single-precision `FLOAT` values are
  widened in MySQL before transfer, which otherwise rounds them to six
  digits. MySQL's floats hold no infinity, so a result past the largest
  float is an `ERROR`. Regular expressions and MariaDB are not supported.
- The SQL runtimes return the smallest and largest of a condition as a
  boolean on every engine; an engine without a boolean type gave 1 or 0.
- BigQuery: a timestamp literal without a time zone before the year 1000,
  such as `datetime(1, 1, 1)`, made its check an `ERROR`: the BigQuery
  client library wrote the year with fewer than four digits. It is now
  sent as ISO text. The engine contract found it.
- PostgreSQL: `qa.sources.PostgreSQL` and `PostgreSQLRuntime`
  (`quollara[postgres]`, PostgreSQL 16 or newer) check tables and views
  inside the database. Each run reads in one read-only `REPEATABLE READ`
  transaction, holding a read lock so that `TRUNCATE` or a rewrite cannot
  empty the table under it; nothing is copied. It connects as `psql` does
  (`PG*` variables, `~/.pgpass`), or through `connect=`. Text compares by
  code point whatever the collation; float sums, products and quotients
  that PostgreSQL would refuse give the IEEE infinity or zero. Regular
  expressions are not supported.
- An engine contract suite (`tests/conformance/test_contract.py`) checks
  that a SQL engine computes what the Polars runtime does, with each table
  loaded once and every case for it in one query. BigQuery and Snowflake,
  billed per query, run it instead of the case-by-case shared suite;
  PostgreSQL and MySQL run both.
- Files and folders on more stores, each an adapter
  (`quollara.sources.stores.Store`) chosen by the location's scheme, so a
  new store is a new class: `s3a://` reads the same bucket and key as
  `s3://`, as Hadoop and Spark write it; `gcs://` as `gs://`; and
  `sftp://user@host:port/path` reads an SFTP server (`quollara[sftp]`),
  with the SSH agent or the keys in `~/.ssh`, and only servers whose host
  key is in `~/.ssh/known_hosts`. `sftp_filesystem(connect)` takes a
  connection you make. A location never holds a password. Stores only
  read. A store's permission, timeout and connection failures are typed by
  their class.
- Checks on the delivery: `qa.Suite(..., delivery=qa.Delivery(...))` says
  what a suite's delivery is, and a run decides it before any check, in
  order: it is there (`availability=`), it can be read, its columns are as
  agreed (`expected_schema=qa.Schema(...)`), and it holds at least
  `min_rows` rows (1 by default, so an empty delivery fails). A delivery
  that is not as expected fails the run, saying why, and no check runs; a
  run that could not look, as for a permission, is still `ERROR`. The
  scheduler says which delivery to look for; Quollara keeps no deadlines.
  Adapters in `qa.delivery` find a delivery: `File()` and
  `FileChangedSince(t)` for a file, `Folder()` and `FilePartition(**values)`
  for a folder, `Table()` and `TablePartition(**values)` for a table, a
  DataFrame or data in memory. A suite refuses an adapter that does not
  apply to its source, naming those that do. `TablePartition` chooses the
  rows, so a suite with a delivery has no `where=`. An agreed schema
  compares names exactly and types by what they hold, names every
  difference at once. It only checks: a CSV file's types are still given
  by `qa.formats.Csv(schema=...)`, a file without a column the format
  types cannot be read (invalid data, no longer not found), and a value
  that cannot be read as its declared type fails the schema. The record's new
  `delivery` object holds what was looked for, when, what was found (each
  file with its size and modified time), each step's outcome, and the
  observed columns; `to_tables()` adds a `deliveries` table, and reports a
  Delivery section. SQL sources say when a table is not there.
- `qa.sources.Folder` reads a folder of files, local or in object storage,
  with one format into one table, and `qa.layouts` reads column values
  from file and folder names: `Hive(file_date=pa.date32())` for
  `file_date=2026-11-12/` folders, `Names("prices_{d:%Y%m%d}.csv")` for
  values in names. Each file is copied and verified; files that differ in
  their columns, and a folder that changes while it is read, fail the read.
  One SHA-256 covers the files read (`fingerprint_covers` `files`).
- `File` reads `s3://` and `gs://` URIs through `pyarrow.fs`, with the
  platform's own credentials, or a `filesystem=` you configured. Its CSV
  options, `schema=`, `null_values=`, `delimiter=` and `encoding=`, move to
  `qa.formats.Csv(...)`, given as `format=`: how bytes are read is the
  format's alone. A missing file raises `DatasetNotFoundError`.
- A recorded URL keeps no query or fragment, so a presigned URL's signature
  never reaches a record or a report.

- `SparkDataFrame(..., fingerprint_rows=True)` records a comparable fingerprint
  of the rows selected by the suite, including duplicates. If the fingerprint
  is unavailable, the report explains why and checks continue on the checkpoint.

- `NotNull`, `Absent`, and the expression methods `is_null()` and
  `is_not_null()` accept `nan_is_missing=True` to count floating-point NaN
  as missing for that check. The default continues to count only nulls.

- A rule's `describe()` includes its `where=` condition. Built-in rules say
  how they handle missing values. The preview and run record show the same
  generated statement, and reports still honor the author's `description=`.

- Arithmetic in conditions: `-`, `*` and `/` (`.sub()`, `.mul()`,
  `.div()`), `-x` (`.neg()`) and `abs(x)` (`.abs()`) join `+`, so
  `(ir.col("quantity") * ir.col("price")).near(ir.col("market_value"),
  within=0.005)` checks a market value to the cent. Every operation gives
  the same result on every runtime, or fails the row: an integer result
  that does not fit 64 bits, a zero divisor, and an integer too large to
  convert to a float exactly each make the row invalid, never a wrong,
  infinite or missing value. An integer with a float, once refused, now
  converts to a 64-bit float, and an integer with a decimal reads as a
  decimal exactly. A decimal with a float stays refused, and so does
  dividing decimals, with a message that says why. Decimal products keep
  every digit. Division gives a 64-bit float. `.near()` allows for the
  rounding of products and quotients by the sizes of their operands, as
  `ir.Near` states; it refuses a computed divisor, whose rounding has no
  bound. Sentences write `quantity × price`, `end − start`, `a ÷ b` and
  `|delta|`. A suite's `where=` refuses arithmetic, as it refused `+`.
- The README is short and user-facing: what Quollara is for, install, a
  quick start, the story of one team's checks from writing them to
  comparing runs over time, and how it works. The reference moves to a user
  guide in `docs/`, with one page per built-in rule and per source. Every
  code block in the README and the guide runs in the test suite, and every
  output they show is what the code prints.
- More built-in row-level rules, one per concept, so common checks need
  no `ir`: `NotInSet` (placeholders and other forbidden values),
  `NotMatches`, `LengthBetween` (characters, as `str_len` counts them),
  `DateFormat` (text that is a real date written in a format such as
  `"%d/%m/%Y"`), `ColumnsAscending` (values never go down from one column
  to a later one), `ColumnsEqual`, `SumEquals` (columns add up to a column
  or a number), `AllOrNone` and `Absent`. `Between` takes `include_low=`
  and `include_high=`, so `Between("amount", low=0, include_low=False)`
  requires amounts greater than 0. `InSet` and `NotInSet` take several
  columns, with combinations of values, such as
  `InSet(["country", "currency"], [("CA", "CAD"), ("US", "USD")])`. Existing
  checks keep their versions.
- `.near()` compares floats up to float rounding: they are equal where they
  differ by no more than storing and adding them can cause, which grows
  with their size, so `0.1 + 0.2` is near `0.3`. `within=` adds a tolerance
  to that, so `1.01` is within `0.01` of `1.0`. `ir.Near` states the
  allowance step by step in Float64, and every runtime computes it in that
  order, so all decide every row alike. Without `within=`, integers and
  decimals compare exactly, as `.eq()`; with it, they are refused, with
  "integers and decimals are exact, so give no within=".
- `.is_valid_date(format=)` takes formats of fixed-width directives, `%Y`,
  `%m`, `%d`, `%H`, `%M`, `%S` and `%%`, with letters, spaces and
  `- / . : , _` between them. Each runtime checks the shape, each part's
  range and the calendar day the same way; none parses the format. Its
  statement reads `order_date is a date written DD/MM/YYYY`.
- `Satisfies` says more conditions in words instead of code: negations
  (`sku does not match '^X'`, `not (lat is 0 and lon is 0)`), a boolean
  column (`ok is true`), two conditions compared (`lat is missing exactly
  when lon is missing`), counts with `count_true` (`exactly 1 of (a is
  '3'; b is '3') is true`), struct fields and list items as paths
  (`order.items[0].quantity > 0`), lengths (`length of sku is 8`), and
  `list_all` and `list_any` (`item.quantity > 0 for every item in
  order.items`). The same words state a `where=` condition.
- A type error in a check's own expression is its own: a check whose
  expressions can fail on a row, such as an `add`, a `parse` or a declared
  CSV column, no longer reports it as `where=: …`, in runs and in
  `qa.testing.evaluate`; and `evaluate` keeps `where=:` on a `where=` that
  can fail.

- A run can be linked to what started it and to the engine's work.
  `qa.run(suite, labels={"pipeline": "daily_orders"})` records text labels
  as `result.labels` and the record's `run.labels`, JSON text with sorted
  keys in tables; reports show each as `Label <name>` under Run ID. A label
  that is not text, or an empty name, raises when `run()` is called,
  without quoting its value. `result.engine_jobs` and the record's new
  `engine_jobs` part, a fifth table, hold the engine's ID for each piece
  of work the run sent and the step it was for: BigQuery job IDs, Trino
  query IDs and Spark job IDs; none on SQL Server, whose driver gives none,
  or Polars. BigQuery jobs are also labelled `quollara_run_id`, and Spark
  jobs tagged `quollara-run-<run_id>` while the run works.
- A run records the part of the data it checked as values: when the
  suite's `where=` is a column equal to a value, or several joined with
  `&`, `result.slice` holds them, such as `{"day": date(2026, 10, 27)}`,
  and the record `slice` and `slice_types`, as exact text and types. It is
  read from the condition, so it is the same on every runtime, and kept
  when the data could not be read; `{}` for every row, null for anything
  else. In tables both are JSON text with sorted keys, to group by. A
  value compared with a column now reads as words, `lit(5).lt(col("q"))`
  as `q > 5`, not as code. `FingerprintCovers` no longer has `rows_read`,
  which nothing used.
- Every check has a version: the SHA-256 of its definition, which the
  record keeps under `definitions`, written as the check reads:
  `"fields": {"column": "quantity", "low": 1, "high": 100}`, with IR nodes
  such as `{"node": "col", "name": "quantity"}`, and a one-key tag only
  where JSON would not keep a value exactly, such as `{"float": "0.95"}`.
  A check's fields, its own `where=`, what it computes and its revision
  set the version; its name and description do not. A suite's version is
  the SHA-256 of its check IDs and versions; reports show its first 12
  characters. `qa.records.to_tables()` adds a `check_definitions` table,
  and `qa.CheckDefinition` holds a definition.
- Each rule class declares its own `revision`, a whole number from 1. A
  suite refuses, when it is created, a field it cannot record, naming the
  check and the field's type (`checks[0] (not_null:quantity): mostly is of
  type numpy.float64, …`); a check changed after its suite was created
  stops the run before reading, naming the check.
- The record's format is version 1, with one JSON Schema in the package
  (`qa.records.schema()`); earlier numbers belonged to drafts before the
  first release. Reports render a run's result directly, and check only a
  saved document. The Data section shows times to the second, like every
  other time in a report.

- A file's declared types never set a column aside. CSV files and CKAN
  datastore dumps are read as text, and a run reads each declared column
  as its type by Quollara's own rules (`quollara.core.parse`), which accept
  what Arrow's CSV reader accepts for valid data; a decimal beyond its
  precision is invalid here, where Arrow kept it. A value that does not
  fit makes only its row invalid for the checks that read it, which name
  the column in `invalid_columns`; the other rows are judged. Each column
  with invalid values is one warning with the counts in `details`
  (`column`, `invalid`, `values`, `expected`). A row the suite's `where=`
  cannot be decided on is kept, and invalid for every check. A CKAN
  `numeric` value Float64 would change is invalid. SQL Server text that is
  not valid Unicode is an invalid value of its column, which stays usable,
  and its failing rows are transferred with that text missing.
  `ReadResult.unreadable_columns` and `SnapshotInfo.unreadable_columns` are
  gone: `ReadResult.declared` and `Snapshot.declared` say which columns are
  read as text, and as what. Failing rows are the rows as read. A CSV
  `schema=` type no text can be read as, such as a list, is refused. The
  JSON document's `schema_version` is 7, since a warning at step `read`
  now counts invalid values.
- New `ir.Expr.parse(type)`, which reads text as a type and fails on a row
  where a value does not fit.
- For runtime and source authors: `Execution.invalid_values` and
  `SqlRelation.invalid_values` name the columns whose values can be
  invalid; reading one fails, as `ir.fails` says.

- A row on which a check's expression fails, such as a sum that overflows
  Int64, is `invalid` for that check, instead of making the whole check an
  `ERROR`. Checks count `invalid` beside `passing`, `failing` and
  `skipped`, and the four add up to `applies_to`; `invalid_columns` names
  the columns whose values were invalid. Invalid rows never pass, so they
  count against what a check requires; aggregates are computed on the
  valid rows. A row a check's `where=` fails on is invalid too. Reports say
  "1 row invalid: add result does not fit signed Int64",
  `qa.testing.evaluate` gives the verdict `invalid: <reason>` and
  `tried.invalid`, and `qa.FailingRows.invalid(check)` gives the rows. The
  JSON document's `schema_version` is 6.
- For rule authors: `ir.count_invalid()` gives a rule the count of its
  invalid rows, which its other metrics leave out; the built-in rules'
  metric for their failing values is `failing`, and `invalid` is that
  count. `ir.fails(expression)` is true where an expression fails on a row.
- For runtime authors: a plan's scope leaves out the rows it fails on,
  instead of failing its keys; runtimes compute `ir.Fails`.

- A column the source could not read as declared is one of
  `result.warnings`, at step `read`, of type `invalid_data`, with the column
  in `details["column"]`, in the data's column order. Its reason never
  quotes a value: "a value is not a valid int64, so the column was read as
  text; if it marks a missing value, list it in null_values=". The CSV and
  CKAN readers log the value with the `quollara` logger. SQL Server counts
  the rows whose text is not valid Unicode. The snapshot's
  `unreadable_columns` is no longer in the JSON document, and the report's
  "was read as text" line is now the warning. The JSON document's
  `schema_version` is 5.

- A check's `error` has the run error's fields: where it stopped (`step`,
  `compute` or the new `decide`), `type`, `raised_by`, `cause`,
  `engine_code`, `details` and `message`; it used to be text. A query an
  engine rejects keeps the engine's code and details, such as Trino's
  `query_id`, on the check's error. A rule's exception is named by its
  class, and its text, which can quote the data, is logged with the check's
  ID. A check with several problems has the first. A type error is
  `invalid_definition`, or `not_found` for a missing column, also when the
  suite's `where=` names one; that run error was `unknown`. The JSON
  document's `schema_version` is 4.
- For runtime authors: `ComputeResult.errors` holds a `QuollaraError` per
  key, in Quollara's words and with its type, raised from the engine's or
  library's own error, if any, in place of a message. An `add` that
  overflows reads "add result does not fit signed Int64" on every runtime.

- Every check that decided says how many rows it applies to
  (`applies_to`): those its `where=` selects, or every row read; it used to
  be set only with `where=`. A check that judges rows one by one also says
  how many `passing`, `failing` and `skipped`, which add up to
  `applies_to`. `failing_count` is `failing`, on results and on a rule's
  `Outcome`, and a check with nothing to judge counts 0 failing rows instead
  of none. The rule's own words are `statement`, in place of `definition`.
  The JSON document's `schema_version` is 3.
- For rule authors: an `Outcome` gives `failing` and `skipped` together, or
  neither, so that a rule cannot leave the rows it did not judge to be
  counted as passing. A rule whose counts are more than the rows it applies
  to makes its check an `ERROR`.

- `result.error` replaces `result.read_error` and `result.runtime_error`. It
  says where the run stopped (`step`), what went wrong (`type`), which part
  reported it (`raised_by`), the original error's class (`cause`), and one
  `message` that says what helps and what was kept. A later failure is one
  of `result.warnings`. `qa.ErrorInfo`, `qa.ErrorType` and `qa.Step` are
  new. The JSON document's `schema_version` is 2.
- `qa.run()` never raises: any error, at any step, is recorded. A failure
  while cleaning up after the checks keeps their results; it used to turn
  into a read error with every check not run, or escape `qa.run()`.
- The full text of an error from outside Quollara, which can quote the data,
  stays out of the result, and is logged with its traceback by the
  `quollara` logger at `WARNING`.
- For runtime authors: `read_error(dataset, error)` names only who raised
  what, and the runner, not the runtime, names the dataset. SQL runtimes'
  refusals name the class and dialect offered.
- Files, downloads, CKAN portals, ZIP archives, in-memory data and the
  Polars runtime say what went wrong: a CSV that is not valid in its
  encoding is `invalid_data`, an HTTP 404 `not_found` with `{"http_status":
  404}` in `details`, CKAN's own error kind is the `engine_code`, and so
  on. A new type, `invalid_definition`, is a suite or source that cannot
  work as defined, such as several ZIP members and no `member=`. Messages
  say the specific fix, such as "Select one with member=.", in place of the
  general advice, and never copy another library's text: httpx's, Arrow's,
  zipfile's and Polars' messages are named by their class, and logged.
- An error in a custom reader of a ZIP member is no longer reported as
  "could not read the ZIP archive"; it is the reader's own error.
- For source and runtime authors: `QuollaraError` takes `engine_code=`,
  `details=` and `helps=` beside `error_type=`, and a run records them. The
  `helps` sentence is also the exception's note, so it shows under the
  message in a traceback.
- BigQuery, Spark, SQL Server and Trino say what went wrong, from their own
  codes, which become the `engine_code`: BigQuery's reason, Trino's error
  name, Spark's condition and SQL Server's SQLSTATE. A query over
  `maximum_bytes_billed` is `limit_exceeded`, a Trino time limit
  `timed_out`, a refused SQL Server login `permission_denied`, a Spark
  input file gone `not_found`. `details` holds BigQuery's job ID and
  location, Trino's query ID and Spark's SQLSTATE. Trino and SQL Server
  used to give one sentence for every failed read ("acquisition failed …;
  verify connectivity, permissions and types"), and Spark copied the JVM's
  whole stack trace into the message; no engine's text reaches a message
  now. A query an engine rejects names its code in the check's error, and
  its text is logged by the `quollara` logger. A Trino `PERMISSION_DENIED`
  fails the run, as a missing table does, instead of one check.

- Remove `qa.export`, its Parquet destinations and manifests, and export
  fields from results and JSON. Reports no longer show a Failing rows
  section or export counts. Request failing rows in memory with
  `qa.FailingRows(limit=...)`, passed to `qa.run(failing_rows=...)`; read
  them with `all()` or `for_check()`. Transfer failures now appear in
  `runtime_error`, keeping the run `ERROR` and completed checks unchanged.
  For runtime authors: the capture contract moves from `core.export` to
  `core.capture`, and `materialize()` raises `ExecutionError`, as
  `ExportError` is gone.

- Declaring a BigQuery, Spark, SQL Server or Trino source without its
  extra raises `qa.MissingDependencyError`, which is also an `ImportError`,
  with the command that installs it: "BigQuery tables need the bigquery
  extra: pip install 'quollara[bigquery]'". It used to surface only when a
  run read the data, as a read error. PySpark other than 4.0, such as a
  platform's 3.5, is refused by its version instead of being told to
  install the extra.

- For runtime authors: inside a list predicate, type rules read a
  `typecheck.Bindings` (the schema, and each enclosing element's type)
  instead of hidden state set by `typecheck.element_scope`, which is gone.
  `SqlDialect.expression` takes the bindings in place of the schema.

- Patterns with an unescaped `[`, or `&&`, `--`, `~~` or `||`, inside a
  character class are refused when the rule is built. Engines read
  `^[a[b]]$` differently: Python and BigQuery match `a]` and `[]`, while
  Polars and Spark match `a` and `b`. Write `\[` for the character `[`.

- For runtime authors: `ComputeResult.failing_rows` is the one field for
  captured failing rows, a `core.capture.CapturedRows` with counts and
  `materialize()`; `pending_rows` is gone. Rows already in memory are
  returned as `InMemoryRows`.

- Every read error names its dataset: BigQuery, Spark, SQL Server and Trino
  now say "could not read dataset 'x': …" as snapshot sources do, through
  one place (`core.sql.open_read`). A SQL source written outside Quollara
  that fails while opening is a read error, where `qa.run` used to raise.

- Add `Suite(where=)`, to check only the rows a condition selects, such as
  today's rows of a table partitioned by day. Every check runs as if the
  table held only those rows, and the run reads only those rows where the
  source can: BigQuery prunes partitions, so tables that require a
  partition filter can be checked; Trino reads a pinned version through the
  condition, or copies only those rows; SQL Server's Unicode check and
  Spark's checkpoint cover only those rows. Polars filters its snapshot.
  The condition can't use `is_duplicated` or `+`. `RunResult.where` holds
  it in words, JSON gains `"where"`, and reports show `Rows  where …` in
  the Data section. `Runtime.bind` and `SqlDataset.open_sql` take the
  condition.

- SQL sources read tables in place instead of copying them for every run.
  - **BigQuery:** queries read the table at one server timestamp, by time
    travel. Runs bill the columns their checks read, not the whole table,
    and need no session.
  - **SQL Server:** the run holds one SNAPSHOT transaction instead of a
    `tempdb` copy, and fails rather than read outside it.
  - **Trino:** Iceberg and Delta Lake tables are pinned to one version. Only
    other relations still need `working_catalog` and `working_schema`,
    which are now optional, and their copy is written in parallel.
  - **Spark:** no longer sorts the DataFrame when reading it.
  - **`where=`:** a check's condition is now a mask over the table, not a
    filter, so a run is one query however many conditions its checks have.
    Failing rows no longer need a numbered copy of the table.

- The BigQuery, Spark, SQL Server and Trino runtimes share one SQL
  execution. After acquiring its read, a run sends one query for the whole
  table and one per distinct `where=` condition. A query an engine rejects
  is split until the rejected check is alone, instead of retrying every
  check. Failing rows come back in one query at export, with no temporary
  table per check. A failed transfer keeps the message of a Quollara or
  source error, and names only the type of any other, whose message can
  quote the data.

- Fix SQL runtimes on suites of realistic size. A query's depth now follows
  its deepest check instead of its number of checks: Spark failed every check
  of a 39-check suite with "Max iterations (100) reached". An all-missing
  (untyped) column used as a condition no longer fails on Spark, and BigQuery
  computes a mean's scale without gathering every row on one worker.
- The shared conformance suite runs on Spark in the default test run, on
  Trino and SQL Server with the integration tests, and on BigQuery when
  `QUOLLARA_BIGQUERY_CONFORMANCE=1` is set beside its project.

- Add optional `quollara[trino]`, native `sources.Trino(...).table(...)`, and
  `runtimes.trino.TrinoRuntime`, tested on Trino 484. Each run copies the
  table or view into an existing working catalog and schema, checks and
  exports from that copy, then drops it. Intervals, `MAP`, `JSON` and
  temporal precision above six digits are reported as unsupported by the
  checks that use them.

- Add optional `quollara[sqlserver]`, native `sources.SQLServer(...).table(...)`,
  and `runtimes.sqlserver.SQLServerRuntime` for SQL Server 2019 and 2022.
  Each run copies the table inside SQL Server under snapshot isolation and
  checks that copy. Strings compare by Unicode code point, whatever the
  column's collation. Regular expressions, nested values and time-zone-aware
  values are reported as unsupported by the checks that use them.

- Add optional `quollara[spark]`, native `sources.SparkDataFrame(...)`, and
  `runtimes.spark.SparkRuntime` for classic PySpark 4.0 sessions. Checks run
  in the caller's Spark application on one materialized read held through
  export. Input rows stay in Spark; only scalar results and selected failing
  rows reach Python.

- Add `list_all` and `list_any` element predicates to the shared IR,
  implemented by the reference, Polars and BigQuery. A missing list gives
  null, an empty list gives true and false respectively, and every element
  is evaluated, so an early verdict never hides a later arithmetic error.
  Predicates can use parent columns and enclosing elements; dataset-wide
  operations such as `is_duplicated` are refused inside them.

- Add recursive shared-IR struct-field access, list length and safe indexed
  access, implemented by the reference, Polars and BigQuery. Nested leaves
  retain exact declared types; missing parents and out-of-range offsets
  propagate null. Reports identify missing selections, while failing-row
  exports retain original parent rows and nested schemas.

- Add optional `quollara[bigquery]`, native `sources.BigQuery(...).table(...)`,
  and `runtimes.bigquery.BigQueryRuntime`. Checks run on a stable server-side
  read, preserve declared decimal types, and export only requested evidence
  through existing destinations. Uploads remain outside the SDK.
- Add reusable SQL relation, parameter, and staged compilation contracts in
  core. GoogleSQL translations preserve the IR's null, NaN, scoped uniqueness,
  checked arithmetic, and approximate-mean semantics.
- Defer remote evidence transfer until export. Transfer and remote-release
  failures retain completed check outcomes and report their separate failure.

- Define a shared accuracy contract for approximate means. Polars widens
  Float32 operands before averaging; quick tests compute the exact mean of
  stored integer, decimal and float values, rounded once. Runtime means may
  differ within the contract, particularly when large opposite values cancel.
- Add explicit absolute tolerances with `Outcome.near(..., within=...)` and
  floating row expressions' `.near(..., within=...)`. Comparisons and
  `Outcome.within` retain their exact thresholds. Reports write a tolerance
  in words, and columns added together as a column wherever a number is
  compared: `subtotal + tax is within 0.005 of total`, `current = proactive +
  reactive`.
- Human reports retain required values' digits and explain small floating
  misses that agree through 15 significant digits. JSON results are unchanged.
- Keep simple float values compact beside high-precision required bounds.
  Row-level `near` raises `TypeError` for unsupported tolerance types and
  `ValueError` for invalid numeric tolerances, matching `Outcome.near`'s
  distinction.

- Fixes from user acceptance testing.
  - `qa.testing.evaluate` reads every row's columns: a key a row leaves out
    is missing in that row, and `schema=` types a column before its values
    are guessed. A column whose values fit no type is a `ValueError` naming
    it, never an `OverflowError`.
  - The mean of finite values is finite, however large they are; infinities
    follow the IR's stated policy. The quick test and Polars runtime follow
    the mean's accuracy contract, rather than promising identical digits.
  - The failing rows of a dataset with no columns keep their count in every
    destination.
  - A destination whose `receive` returns no mapping of the columns it left
    out is recorded as rows not saved, instead of crashing `qa.run`.
  - A custom reader passed as `format=` gets `.gz`, `.bz2`, `.xz`, and
    `.zst` files as they are.
  - A CSV read error for rows with the wrong number of fields counts and
    numbers them, without quoting them. Reports hold no rows; the docs no
    longer say they hold no values, since an observed maximum, or a value
    a column's type cannot hold, is one.
  - The docs say what a destination saves: the columns it can hold, the
    rest listed in `failing_rows.left_out`, and nothing from a run that
    cannot read its data, which leaves the earlier run's rows in place.
    CKAN's say a `numeric` column Float64 would change is read as text,
    not that the run fails. The README's module layout is current.
- Valid data never blocks unrelated checks.
  - A CSV value its declared type cannot hold, or a CKAN `numeric` value
    Float64 would change, sets only that column aside as text, recorded in
    `SnapshotInfo.unreadable_columns` and warned about in the report's Data
    section; checks that read it are `ERROR`, the others run.
  - The Polars runtime loads only the columns the checks read. It relabels
    zoned timestamps UTC, decodes run-end encoding, and narrows a
    `decimal256` of up to 38 digits, all exactly. A column it still cannot
    load is an `ERROR` for the checks that read it, never a crash; a Polars
    panic is a runtime error.
  - Failing rows are captured from columns of every Arrow type.
  - Parquet destinations leave out the columns Parquet cannot hold, and say
    so in the file's provenance and as a warning in the report's Failing rows
    section. `receive` returns the columns a destination left out.
- Report CKAN HTTP failures with the requested resource or dataset, endpoint,
  status, and available server detail; HTML 404 responses no longer incorrectly
  suggest the portal is not CKAN.
- Allow `ParquetDataset(partition_names={"run_id": "quollara_run_id"})` to
  preserve business columns that share names with export partitions. Record
  and validate a stable layout per root; a root holding files without one is
  refused.
  Correct collision advice for mandatory `run_id`; first root setup must be
  serialized and reserves metadata even if the following run fails.
- Read ZIP members and explicitly encoded CSV files through `File` and CKAN file
  resources, retaining archive, member, and parsing provenance.
- Share reusable `formats.Csv` and `formats.Parquet` table readers across file
  and CKAN sources.
- Keep CKAN datastore interpretation in its default format reader. Explicit CSV
  readers inspect the same dump without inheriting metadata types or dropping
  `_id`; completeness verification uses the parsed table's row count.
- Check strict ISO calendar dates, numeric addition, and counts of true predicates
  across columns through portable IR expressions and existing `Satisfies` rules.
- Report run-level problems once, in the report section they concern: a read
  error under Data, a runtime failure under Run, and the failing rows' fate
  under a new Failing rows section (where they were saved and how many, or why
  not). `RunResult.read_error`, `runtime_error`, and `failing_rows` replace
  `execution_error`, `exported_to`, and `export_error`, in the JSON report too.
  Checks that could not run are `NOT_RUN`, not `ERROR`; a failed write leaves
  the checks' results as computed; a run that read nothing writes nothing.
  Completion timing includes destination writes.
- Correct constant row-expression cardinality and isolate data-dependent runtime
  errors so unrelated checks still compute.
- Report a literal the Polars runtime cannot hold, such as an integer beyond
  128 bits or a decimal with more than 38 digits, as that check's `ERROR`
  naming the literal; it no longer stops the run. A literal that fails to
  translate for another reason is that check's `ERROR` too.
- Never round a CKAN `numeric` value silently. The default datastore reader
  still reads `numeric` columns as `float64`, but fails the snapshot, naming
  the column and value, when a value would change; declare `pa.float64()` to
  accept the rounding, a decimal, or text in `schema=`.
- Pass a custom format reader its file as is, even when the file is a ZIP
  container such as a workbook. ZIP bytes under another name are opened as an
  archive only for the built-in CSV and Parquet readers, or with `member=`.
- Write the console report to a log, a file, or a pipe as exactly the text
  `to_text()` returns: `show()` no longer pads lines with trailing spaces
  outside a terminal.
- Report a CSV field of only spaces or tabs in a typed column as such, rather
  than as the value `''`, which read as an empty, missing field.
- Write values in type errors and runtime messages as descriptions write
  them, such as `2026-01-01 12:00:00` instead of a Python `datetime(...)`
  expression; text stays quoted.
- Compare timestamps and durations stored in seconds or milliseconds
  exactly with values written to the microsecond, including `between` and
  `is_in`. Polars truncated the value to the column's unit, so on a
  millisecond column holding `12:00:00`, `ne(12:00:00.000500)` failed; runs
  now agree with `qa.testing.evaluate`.

### Changed

- Every accepted check has the same meaning in `qa.testing.evaluate` and
  every runtime. Patterns now refuse `\d`, `\D`, `\w`, `\W`, `\s`, `\S`,
  `\b`, `\B`, `\<`, `\>`, named characters (`\N{…}`), octal escapes such
  as `\0`, comments (`(?#…)`), a repetition with no minimum (`{,3}`), and
  the inline flags `i`, `u`, and `x`; `m` and `s` remain. Escapes are
  refused inside character classes too. Write sets such as `[0-9]` or
  `[^ \t\r\n]`, cases such as `[Ww]omen`, `<` for `\<`, `\x00` for `\0`,
  and `{0,3}`; remove `u` and `x`, and lay out a long pattern by joining
  Python strings, each with its own comment. `qa.testing.evaluate` now
  matches `$` at each line end under `(?m)`, as runs do.
- A number written in a comparison, `between` bound, or `is_in` set is
  read as a value of the other operand's number type, exactly. Whole floats
  and decimals can compare with integer columns, and exactly representable
  integers and decimals can compare with floating columns. A float against
  a decimal column means the decimal it prints as: `0.01` is decimal
  `0.01`. Values that cannot be read exactly produce `ERROR` with advice.
  Comparisons widen Float32 values exactly before comparing floating literals,
  including `between` and `is_in`; Polars no longer rounds those literals down
  to Float32.
- Comparisons between columns or expressions of different number types
  now produce `ERROR`; declare one type for both, for example with
  `schema=`. When comparing two literals, write both as one number type.
- Bounds of different number types, such as `Between("x", 10, 5.0)`, are
  ordered as values of the column's type, so reversed bounds of that kind
  are the check's `ERROR` when the suite runs, rather than an error when it
  is defined. Bounds of one number type are still checked when defined.
- Runtimes choose how a dataset is read. `Runtime.bind(dataset)` replaces
  `Runtime.compute(table, plan)` and `Runtime.supports()`: it refuses a
  dataset it cannot read before reading anything, and returns a context
  whose execution computes plans on what was read. Runs export failing rows
  before leaving that context. `PolarsRuntime.compute()` is removed.
- `Dataset` requires only `name`. A dataset that takes snapshots is a
  `SnapshotDataset`, as every built-in source is; the Polars runtime reads
  those. Annotate a variable `SnapshotDataset` to call `snapshot()` on it.
  A dataset the runtime cannot read makes every check `ERROR` with the
  reason, such as `polars cannot read dataset 'orders': it reads a dataset
  by taking a snapshot of it, and OrdersTable has no snapshot()`.
- Runs type-check every metric, failing-row condition, and `where=` once,
  with `typecheck.check_plan`, against the new `Execution.schema`, before a
  runtime computes them. Runtimes receive only well-typed keys and no longer
  type-check. Type errors and their precedence are unchanged.

### Removed

- Remove the public `RowCount` rule and CSV record-diagnostic mode. Built-in
  checks focus on row-level data quality, including conditions across columns
  and uniqueness across rows. Result row counts, source completeness
  verification, and custom-rule aggregation remain available. Remove the
  separate format-reader record-count field used by diagnostic mode.

## 0.1.0 — 2026-10-20

The first release.

### Checks
- Suites of checks, declared in Python and validated when defined:
  `NotNull`, `Unique`, `Matches`, `InSet`, `Between`, `RowCount`, and
  `Satisfies`, with
  `mostly`, `severity`, `name=`, and `description=`, the check in your own
  words, which reports show instead of the generated sentence.
- One missing-value policy: a rule skips the rows where a value it needs is
  missing, and results and reports say how many and which column
  (`skipped`, `missing_columns`). `NotNull` is the rule that requires a
  value. Rules say "missing", not "null".
- `where=` on every rule, custom ones included: the check runs on the rows
  a condition selects, as if the data held only those. Results record how
  many rows it applied to (`applies_to`), and reports say the condition in
  words and "applies to 4 of 8 rows".
- `Satisfies(condition)`: every row satisfies a condition across columns,
  such as `shipped_at ≥ created_at`, skipping the rows it can't decide for
  a missing value.
- `qa.testing.evaluate(rule, rows)`: try a check on a few example rows
  before any real data. Each row gets a verdict, fails, passes, skipped
  and which column was missing, or out of scope, shown as a table. It
  computes with Quollara's own definition of each expression, with no
  engine, and returns the failing and skipped rows for assertions.
- Custom rules: a frozen dataclass that asks for aggregations and decides
  from their values, by a range with `Outcome.within()` or by any condition
  with `Outcome.passed_if()`. A suite checks that a rule hands over
  expressions when it is defined: Python's `==` instead of `.eq()` is a
  `SuiteDefinitionError` there, not a failure when the suite runs.
- One pass over the data for a whole suite, on Polars.
- A guarantee: every check computes exactly what it declares, or reports
  `ERROR` and why. `FAILED` (bad data) and `ERROR` (a check that could not
  run) are distinct.

### Data
- Every run checks a snapshot: the complete data, read once, verified, and
  recorded with its source, modification time, time taken, and SHA-256.
- Sources: `InMemory` (DataFrames, Arrow tables, dicts); `File` (local or
  `http(s)`, CSV or Parquet; CSV columns are text unless declared, and only
  empty fields are missing); `Ckan` (an open-data portal's files and
  datastore tables, with declared types and row-count verification).

### Results and reports
- Results as plain data, with `raise_for_failures()` for pipelines and a
  versioned JSON document, the record to keep or send on. A check records
  what it observed, whether that is a share or a count, and the range it
  required; each value comes with the name of its type.
- Reports: the terminal (with links), plain text, JSON, and a
  self-contained HTML page; in notebooks, a result shows its HTML report.
  They read top to bottom: the suite and its status, then labeled
  sections for the summary, the data checked, the checks, and the run.
  Checks show what was observed beside what was required, with shares as
  percentages and requirements as ranges such as `≥ 98%`, and a note for
  the rows a check skipped.

### Failing rows
- Destinations: `Memory`, `Parquet` (one file per run), and
  `ParquetDataset` (a partition per run), locally or in S3, GCS, or Azure.
  Every file records the run and snapshot its rows came from, with the
  JSON report's own fields; a dataset partition is complete once its
  `_manifest.json` exists. A failed write makes the exporting checks
  `ERROR`.
