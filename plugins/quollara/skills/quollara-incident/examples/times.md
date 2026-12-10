# When the delivery came

## The situation

The checks looked for the file for 1 January at 6:00 AM and at 7:00 AM,
and its availability step failed both times. The source's modified time is
7:30 AM. The run at 8:00 AM found the file and passed, and the consumers'
suite passed at 8:10 AM. The team's expectations are not in the workspace.

## Done well

The agent writes three facts, each with its own label: the file was last
written at 7:30 AM, a check first found it at 8:00 AM, and the data was
first known to be usable at 8:10 AM. It writes that the file was not there
at 6:00 AM or 7:00 AM. It asks where the team keeps its expectations, and
calls the delivery neither late nor on time until it has them.

## Done badly

The agent writes that the file arrived at 7:30 AM, and that it was late
because the other files were written before 6:00 AM. The modified time
becomes an arrival time, and the usual time becomes a deadline that nobody
agreed. It writes that the delivery of the day before passed at 6:00 AM,
the schedule's usual time, without reading that delivery's runs: they
passed at 8:30 AM.

## The rule

Name each time for what it is, take it from the run that it names, and
only the team's expectations make a delivery late. See rules 4, 6 and 10
in `references/records.md`.
