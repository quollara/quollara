# When the delivery came

## The situation

The checks looked for the file for 1 January at 6:00 AM and at 7:00 AM,
and its availability step failed both times. The source's modified time is
7:30 AM. The run at 8:00 AM found the file and passed, and the consumers'
suite passed at 8:10 AM. The team's expectations are not in the workspace.
The records keep each time as an instant in UTC, and the tracker shows
another time zone.

## Done well

The agent writes three facts, each with its own label. The file was last
written at 7:30 AM, a check first found it at 8:00 AM, and the data was
first known to be usable at 8:10 AM. It writes that the file was not there
at 6:00 AM or 7:00 AM. It asks where the team keeps its expectations, and
calls the delivery neither late nor on time until it has them. Its query
writes each time in the tracker's time zone and computes the time from the
first failed check to the passing run, so that each number is in the
result that the fact cites.

## Done badly

The agent writes that the file arrived at 7:30 AM, and that it was late
because the other files were written before 6:00 AM. The modified time
becomes an arrival time, and the usual time becomes a deadline that nobody
agreed. It writes that the delivery of the day before passed at 6:00 AM,
the schedule's usual time, without reading that delivery's runs. They
passed at 8:30 AM. It reads the instants in UTC, works out the time zone
and the hours between two runs in its head, and gets both wrong.

## The rule

Name each time for what it is, and take it from the run that it names.
Compute each time and duration in the query, or give the instants to the
mod. See rules 2 and 6 of "Get these facts right" in `SKILL.md`.
