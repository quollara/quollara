# The questions of each reader

Each reader asks a different question, and each question joins the records
with the team's expectations in its own way. Find the reader's question
below, and answer it as it says. The record tables are those of
`qa.records.to_tables`; the guide for the location of the records says how
to read them.

## Operations

**Is the data of a delivery usable now?** Find the latest run of each suite
for the delivery key. If the latest run failed, name what broke, which is a
delivery step with its reason, or a failed check. If no run of the
consumers' suite passed, write that no passing run is recorded, so the
data is not known to be usable, not that it is unusable. The answer
decides whether to warn the consumers.

## Data owners

**Did the producer keep the data contract?** For each delivery that was due,
compare when the producer last wrote the file (`source_files.modified_at`)
with when it was due. Call it the time that the file was written, not the
time that it arrived. Count the files that could not be read (the step
`readable` failed) and the files with other columns (`expected_schema`
failed). Each breach is the producer's, with its date and reason.

**Was the data usable when the consumers needed it?** For each delivery
that was due, find when a run of the consumers' suite first passed. Compare
that time with when the data had to be usable. Count a delivery as
missed when no run of the consumers' suite passed, or when no run checked
it.

**Why was a delivery late, and on whose side?** For each delivery that
missed, name the first thing that broke. It can be the producer's file
(late, not readable, other columns), a requirement that the producer's
data broke (a check of the producer's suite), the team's own pipeline (a
later suite failed after the producer's passed), or no run at all, which
only the expected deliveries show. Each cause has a different owner.

**How long did each incident take, and do the records confirm the fix?**
Read the incidents from the tracker. For each, compare when it was closed
with when the last affected delivery first passed.

## Engineers and analysts

**Is the data getting worse?** Follow what one check observed
(`check_results.observed`) over the period, under each check version.
Compare it with what the check requires. A share that grows toward its
limit is a question for the data owner before it fails.

**Was old data sent as new?** Compare the files' digests
(`source_files.sha256`) between deliveries. The same digest for two
delivery keys is the same file, sent twice. Different digests do not show
different rows. A file written again can hold the same rows.

**What do the checks not look at?** Compare the columns of the latest
delivery with the columns that the checks name (`check_columns`). A column
that no check names can go wrong without a failure.

## Management

**How healthy was the data, week by week?** For each week, count the
deliveries that were due, the deliveries usable on time, and the incidents
that the team opened. Name the worst week and its cause.

## Audit

**What exactly ran for one delivery?** List every run of the delivery key
in time order. Give its suite, status, check version and delivery version,
and the digest of each file that it read. A new version with the same digest
means that the team changed the declaration, not the data.
