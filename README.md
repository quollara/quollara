<p align="center" class="qa-hero">
  <img src="docs/assets/wordmark.png" alt="Quollara" width="560">
</p>

<!-- live -->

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

New York City publishes the trips of its green taxis as one file for each
month. Imagine that your team reports how many passengers ride in them. A trip
without a passenger count is missing from that report, so you agree with the
data owner that at least 90% of the trips in each file must have one.

You want to know two things. Can you use this month's file, and is the data
getting better or worse? This example answers both for ten months of the real
files. It downloads about 13 MB and needs only the base install.

### Declare what you expect

A suite holds what you agreed about a dataset. It names the data, the delivery
that you expect and the checks that the data must pass.

```python
from datetime import date

import quollara as qa

TLC = "https://d37ci6vzurychx.cloudfront.net/trip-data"


def trips_suite(month: date) -> qa.Suite:
    """Returns what the team expects of one month's trip file."""
    return qa.Suite(
        "green_taxi_trips",
        # Where the data lives.
        dataset=qa.sources.File(f"{TLC}/green_tripdata_{month:%Y-%m}.parquet"),
        # What the producer delivers, which is one file for the month.
        delivery=qa.Delivery(availability=qa.delivery.File(month=month)),
        # What the data owner requires of the trips.
        checks=[qa.rules.NotNull("passenger_count", mostly=0.9)],
    )
```

### Check each month's file

`qa.run` checks one delivery, here with Polars in your Python process, and
`to_dict` turns the result into a record that you can keep. In production, a
scheduler does this when each file arrives.

```python
from quollara.runtimes.polars import PolarsRuntime

MONTHS = [
    *(date(2024, month, 1) for month in range(10, 13)),
    *(date(2025, month, 1) for month in range(1, 8)),
]

records = []
for month in MONTHS:
    result = qa.run(trips_suite(month), runtime=PolarsRuntime())
    records.append(result.to_dict())
```

### Read the history

Each record keeps what the check measured, whether it passed or failed.

```python
for record in records:
    check = record["checks"][0]
    missing = check["failing"] / check["applies_to"]
    print(
        record["run"]["delivery_key"],
        check["status"],
        f"{missing:5.1%} without a passenger count",
        sep="   ",
    )
```

```text
month=2024-10-01   passed    2.9% without a passenger count
month=2024-11-01   passed    3.0% without a passenger count
month=2024-12-01   passed    3.7% without a passenger count
month=2025-01-01   passed    3.8% without a passenger count
month=2025-02-01   passed    5.4% without a passenger count
month=2025-03-01   passed    6.9% without a passenger count
month=2025-04-01   passed    6.1% without a passenger count
month=2025-05-01   passed    5.9% without a passenger count
month=2025-06-01   passed    7.7% without a passenger count
month=2025-07-01   failed   10.8% without a passenger count
```

The status answers the first question. You can use the file of every month up
to June. The file of July breaks the agreement.

The measurements answer the second. The share of trips without a passenger
count more than doubled between October and June, while every check passed. A
team that keeps these records can ask the producer about it in the spring,
before any file breaks the agreement, and can show afterwards whether the fix
worked.

To see the full account of one run, print its [report](docs/reports.md) with
`qa.report.show(result)`. To check each file when it is due and save its
record, [run the suite from Airflow](docs/scheduled/airflow.md).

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

## Working with Claude Code

The [Quollara plugin for Claude Code](plugins/quollara/README.md) brings
Claude into your team's data incident loop. Claude works from your run records
to investigate an incident, follow the fix until the data passes again, and
propose a change that prevents the next one. It keeps the incident's ticket
current along the way, and reports on how your deliveries went over a period.
Your team reviews its work to close the loop, and keeps decisions such as
telling the producer or changing a check.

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
