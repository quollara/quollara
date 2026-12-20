<p align="center" class="qa-hero">
  <img src="docs/assets/wordmark.png" alt="Quollara" width="560">
</p>

**Quollara is a Python library that helps data teams and AI agents manage
data quality over time.**

The records that help you investigate a data incident today can also help you
determine, months later, whether the steps you took to prevent it from
recurring have worked.

Quollara checks each delivery against the producer's contract and the data
against your business requirements. Each [run record](docs/records.md) links
the results to the delivery and identifies which version of each check ran.
You can load these records into your warehouse as
[tables](docs/record-tables.md) and join them with your incident history.

With access to that history, an AI agent can compare deliveries before and
after a fix and show how often the problem recurred. If the agent finds that
fewer deliveries failed, your team can use the same records to verify whether
the data improved or the check changed.

Engineers, data owners and agents work from the same records as they detect,
triage, diagnose, resolve, prevent and report data incidents. Together, these
six steps form the data incident loop.

## The data incident loop

<picture>
<source media="(prefers-color-scheme: dark)" srcset="docs/assets/diagrams/loop-dark.svg">
<img src="docs/assets/diagrams/loop-light.svg" alt="The data incident loop">
</picture>

### Detect

*Find out before it affects your consumers.* Quollara checks each data
delivery against its contract with the producer, and turns your business
requirements into checks on the data itself. Each check gives the same answer
wherever the data lives, in files or in your warehouse. Every run tells you
whether the delivery arrived as agreed and whether the data meets each
requirement, where it lands. With that answer, your pipeline can hold back
data that fails, and your team can warn consumers before they use it.

### Triage

*Understand what kind of failure it is.* Every result tells you whether the
data delivery broke its contract or the data broke a requirement, and keeps a
check that could not run apart from both, so a broken check never looks like
bad data. Check a delivery where it lands and again after your pipeline loads
it, and you also see whether it went wrong before your pipeline or inside it.
Your team knows from the first minute whether the response is a request to
the producer, a fix in its own pipeline, or a correction to a check.

### Diagnose

*Find the exact cause.* Every failure comes with its cause. A delivery that
broke its contract says how, and a requirement that failed says how many rows
broke it and can collect them. Engineers start the fix from the cause, and
data owners can tell consumers what is wrong and how much of the data it
affects.

### Resolve

*Resolve incidents faster.* The report gives the full account of a failure,
from the data delivery to each requirement that failed and why. With the
failing rows the run collected, it is ready to share in the incident ticket
with every stakeholder, from the producer to the consumers waiting for the
data. After the fix, the next run is recorded under the same delivery and
confirms the recovery. Your team closes the incident with evidence and can
tell stakeholders when the data became usable again.

### Prevent

*Stop the same problem from coming back.* Add a check for what the incident
taught you, and every later data delivery is held to it. Each check states
its requirement in plain words, so the data owner can confirm it means what
was intended before it goes live. Afterwards, the records show whether the
problem has returned, so you can show consumers and management that the fix
holds.

### Report

*Show how your datasets are doing, the same way whoever asks.* Engineers look
for what keeps failing and which data is not checked at all. Data owners need
to say how often each cause occurred and whether producers kept their
contracts. Senior management needs the overall state of data quality and its
trend, to decide where to invest.

Quollara records every run in one data model, designed backwards from these
questions. It records what happened and leaves the judgement to your team,
since what counts as late, healthy or an incident differs from team to team.
Those facts stay comparable over time. Every record names the version of each
check that ran, so your team can always tell whether the data improved or the
check was loosened. The records also fit the tools your team already uses.
They load as tables into your warehouse and join with the calendars, owners
and producers you already keep. Run after run, they grow into a history of
your data quality that answers your questions.

## How it works

<picture>
<source media="(prefers-color-scheme: dark)" srcset="docs/assets/diagrams/parts-dark.svg">
<img src="docs/assets/diagrams/parts-light.svg" alt="The parts of a Quollara run">
</picture>

You declare a suite: where the data lives, the delivery it must match, and
the checks of your business requirements. `qa.run` reads the data with a
runtime, in your Python process or inside the engine that holds the data, and
gives back a result. You show the result as a report, keep it as a record, and
load the rows that failed. [Concepts](docs/concepts.md) explains each part.

## Install

With pip:

```sh
pip install quollara
```

With uv:

```sh
uv add quollara
```

Quollara needs Python 3.12 or newer. The base install checks data in memory and
in files, and computes the checks with Polars in your Python process. SFTP and
each database or warehouse need an extra, listed in [checking data where it
lives](#checking-data-where-it-lives).

## Quick start

A suite holds a dataset and the checks it must pass. Each check applies a
built-in rule to a column. `qa.run` runs the suite with a runtime, here Polars
in your Python process, and `qa.report.show` prints the result.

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

result = qa.run(suite, runtime=PolarsRuntime())
qa.report.show(result)
```

```text
orders: FAILED

Summary
  Checks            0 passed, 0 warned, 3 failed, 0 errors (3 checks)
  Rows read         4
  Suite version     7fa4eeb992a8

Data
  Dataset           orders
  Source            in-memory dict
  Source kind       in memory
  Data as of        2026-11-03T04:12:44+00:00
  Fingerprint       unavailable
  Consistency       shared memory
  Missing           no value, or not a number

Checks
Status   Check                                                         Observed   Required   Failing
────────────────────────────────────────────────────────────────────────────────────────────────────
FAILED   not_null:order_id                                                  75%       100%         1
         order_id has no missing values
         1 of 4 rows is missing order_id
FAILED   between:quantity                                                   75%       100%         1
         quantity is between 1 and 100. Rows missing quantity are
         skipped.
         1 of 4 values is outside [1, 100]; values range from 1 to
         250
FAILED   in_set:status                                                      75%       100%         1
         status is one of 'new', 'paid', 'shipped'. Rows missing
         status are skipped.
         1 of 4 values is not in the set

Run
  Run ID            51d65795-8b68-4b67-bb25-f71dbb36318f
  Started at        2026-11-03T04:12:44+00:00
  Duration          0.01 s
  Runtime           polars
  Quollara version  0.1.0
```

The report reads from top to bottom. The summary says how the run went, the
data section says what was read and when, and each check shows its status, what
it asks in plain words, how many rows failed it, and why.

## Checking data where it lives

To check data where it lives, install the extra named after its engine. Each
extra brings that engine's source and runtime, so the checks run inside the
engine and the data stays there.

| Extra | Checks |
| --- | --- |
| `quollara[bigquery]` | BigQuery tables, inside BigQuery |
| `quollara[spark]` | Spark DataFrames, in your Spark session |
| `quollara[sqlserver]` | SQL Server tables, inside SQL Server |
| `quollara[trino]` | Trino tables and views, inside Trino |
| `quollara[postgres]` | PostgreSQL tables and views, inside PostgreSQL |
| `quollara[mysql]` | MySQL tables and views, inside MySQL |
| `quollara[snowflake]` | Snowflake tables, inside Snowflake |

Files on S3 and Google Cloud Storage need no extra. Files on an SFTP server
need `quollara[sftp]`.

You can combine extras, as in `quollara[bigquery,trino]`. Where a platform
already supplies Spark, install `quollara` alone, and the Spark source uses the
platform's PySpark. If you declare a source whose extra is missing, Quollara
raises `qa.MissingDependencyError` with the command that installs it.

## Where to go next

[Concepts](docs/concepts.md) explains the parts of Quollara and how they fit
together, with a first run you can copy. From there, the [user
guide](docs/README.md) links the pages for each step of the data incident
loop, from detect to report. Each part has its own section:
[suites](docs/suites/README.md), [sources](docs/sources/README.md),
[deliveries](docs/deliveries/README.md), [check options](docs/checks.md),
[conditions](docs/conditions/write.md), the [built-in
rules](docs/rules/README.md), [runtimes](docs/runtimes/README.md), and
[results and records](docs/results.md).

[The data incident loop](docs/incident-loop/README.md) shows the whole loop
on one team's data: a quarter of green taxi trips, seven incidents handled
from the first alert to the fix, and the report that each role needs at the
end of the quarter.

## Contributing

Issues from real use help Quollara most. [Contributing](CONTRIBUTING.md) says
how to report an issue or share a use case, and
[SECURITY.md](SECURITY.md) says how to report a vulnerability privately.

## License

Quollara is licensed under the [Apache License 2.0](LICENSE).
