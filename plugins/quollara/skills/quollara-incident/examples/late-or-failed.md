# Late, or failed

## The situation

Two deliveries were not usable at the time that the team agreed. The first
was not there in time: its availability step failed in the runs before the
agreed time, and passed in a run after it. The second was there in time,
but its run failed a later step, such as `expected_schema`, with a reason
code.

## Done well

The agent calls the first delivery late and the second failed. It names
the owner of each: the producer's timing for the first, and the changed
data or the declaration for the second.

## Done badly

The agent calls both deliveries late, because both missed the agreed time.
The second delivery goes to the wrong owner, and nobody looks at the change
that failed it.

## The rule

Keep late and failed apart. See rule 3 in `references/records.md`.
