# What the records mean

Quollara writes one run record for each run of a suite. A record says what
the run observed: the delivery, its steps, the checks and their results. It
never says why something happened.

## A run and its delivery

A suite declares the checks that a dataset must pass. A run of the suite
checks one delivery of the dataset, which its `delivery_key` names, such as
the date that the delivery covers. One delivery can have several runs: a retry, a rerun
after a fix, or a rerun under a changed declaration. `run_id` names one run.

The run's header (`run`, or the table `runs`) gives its suite, delivery
key, start and end times, and status. It also gives the delivery's
evidence: when the source was last modified (`source_modified_at`), when
the delivery was written (`delivery_written_at`), and how many rows it had.

## Statuses

A run's status is `passed`, `warned`, `failed` or `error`. `error` means
that the run could not finish, for example when a source could not be
read; it says nothing about the data.

A delivery's steps come first: `availability`, `readable`,
`expected_schema` and `rows`. Each step is `passed`, `failed` or `not_run`.
A failed step has a reason code, such as `file_missing` or
`columns_mismatch`. The table `reasons` gives the `meaning` of each
`code`. When a step fails, the steps and checks after it do not run, and
`stopped_by` names the step that stopped them.

A check's status is `passed`, `warned`, `failed`, `error` or `not_run`. A
check gives the value that it observed and the range that it requires. It
fails when the value is outside the range.

## Versions

Each check has a `check_version`, and each delivery declaration a
`delivery_version`. A version changes when the declaration changes: a new
bound, a new column, a changed rule. The same version means the same
requirement. A run's source has a fingerprint (`source_fingerprint`), and
each file that the run read has a `sha256` digest in `source_files`. The
same fingerprint or digest means the same data.

## Reading several runs

The latest run of a delivery key says where the delivery stands. Before you
say that the data changed, compare the runs' fingerprints and versions. A
run that passes on the same digest after a version changed passed because
the requirement changed, not the data. The same digest shows the same
file. Different digests show different bytes, not different rows: a file
written again can hold the same rows.

A day with no run is a day that no check looked at. A missing run is not a
passing run.

## Times

Each time in a record is the time of one thing. The source's modified time
is when the file was last written, not when it arrived. The start of the
first run that found the delivery, and the start of the first passing run
of the consumers' suite, are times of their own. When the data was usable
depends on the team's agreement: the time that it was written, the time
that it reached its destination, or the time that a check passed. Say
which time you use.

The records keep times in UTC. The ticket shows them in the tracker's time
zone.
