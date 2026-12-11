# A failed run, then a later run

## The situation

A check failed on a delivery. Later, the delivery was loaded again, and a
new run of the same suite and delivery key passed the check.

## Done well

The agent reads every run of the delivery key, in the order that the runs
started. It finds the passing run, records Resolve as passing, with the
time of the passing run, and asks the team to confirm. It still writes what
failed and why, because the failure happened and the team can learn from
it.

## Done badly

The agent reads the failed run and stops. It writes that the delivery is
still broken, and adds an action item to fix data that is already right. In
another ticket, it finds the passing run and records the incident as
resolved before the team says so.

## The rule

Judge a delivery by its latest run. See rule 3 of "Get these facts right" in
`SKILL.md`.
