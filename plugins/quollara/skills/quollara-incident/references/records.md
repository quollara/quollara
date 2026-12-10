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
`columns_mismatch`. The table `reasons` gives the `meaning` of each
`code`. When a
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
   passed because the requirement changed, not the data. Never call it a
   corrected or a new file.
3. Keep late and failed apart. A delivery is late when it was not there in
   time: its availability step failed, or the source was modified after the
   time that the team agreed. A delivery that was there in time and failed
   a step or a check is failed, not late.
4. Keep the times apart, and name each one for what it is. The source's
   modified time is when the file was last written, not when it arrived.
   The first run that found the delivery, and the first passing run of the
   consumers' suite, are times of their own.
5. When the data was usable depends on the team's agreement: the time the
   data was written, the time it reached its destination, or the time a
   check passed. Say which time you use.
6. Only the team's expectations make a delivery late or on time. The usual
   time of a file or a check is a pattern, not an agreement. Without the
   expectations, say when the delivery was written and when the checks saw
   it, and call it neither late nor on time. If you find no expectations,
   say that you found none, never that none exist.
7. A place that looks like the team's expectations, such as a table of due
   times beside the records, is the team's only when the team says so.
   When the team can answer, ask before a finding rests on it. When nobody
   will answer, name the place in each sentence that rests on it, the
   headline too, such as "after the due time in the table of due times".
8. A day with no run is a day that no check looked at. Missing runs are not
   passing runs, and a day that one suite never checked is not a pass of
   that suite.
9. The records show what each run observed, not what happened between
   runs. Never tell how the data came to be as a run saw it: say what the
   run observed, and ask the owner of that step how it happened.
10. The same digest shows the same file. Different digests show different
    bytes, not different rows: a file written again can hold the same rows.
11. Take each time and count from the result of the call that read it, for
    the run that the fact names. Never fill one in from memory, from another
    run, or from the usual time of the schedule. A neighbouring delivery
    has runs of its own: read them before you give its times.
12. The records keep times in UTC. Write them in the tracker's time zone.
