# What the records mean

Quollara writes one run record for each run of a suite. A record says what
the run observed: the delivery, its steps, the checks and their results. It
never says why something happened. Read the records with the rules below
before you state a finding.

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
`columns_mismatch`. The table `reasons` gives each code's meaning. When a
step fails, the steps and checks after it do not run, and `stopped_by`
names the step that stopped them.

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

## Rules for reading

1. Judge a delivery by its latest run. A failed run that a passing run of
   the same delivery key follows is resolved. Never call it open.
2. Before you say that the data changed, compare the runs' fingerprints and
   versions. A run that passes on the same digest after the version changed
   passed because the requirement changed, not the data.
3. Keep late and failed apart. A delivery is late when it was not there in
   time: its availability step failed, or the source was modified after the
   time that the team agreed. A delivery that was there in time and failed
   a step or a check is failed, not late.
4. When the data was usable depends on the team's agreement: the time the
   data was written, the time it reached its destination, or the time a
   check passed. Say which time you use.
5. A day with no run is a day that no check looked at. Missing runs are not
   passing runs.
6. The records keep times in UTC. Write them in the tracker's time zone.
