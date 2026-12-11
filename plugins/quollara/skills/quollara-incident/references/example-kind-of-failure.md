# The kind of failure

## The situation

Three deliveries were not usable at the time that the team agreed. The
first was not there in time. Its availability step failed in the runs
before the agreed time, and passed in a run after it. The second was there
in time, but its run failed a later step, such as `readable`, with a reason
code. The agent's first query reads only the availability step of each
run. For the third delivery, that query shows a failed run whose
availability step has no reason code.

## Done well

The agent calls the first delivery late and the second failed, and names
the owner of each. The producer's timing owns the first, and the producer's
file owns the second. For the third, it reads every step of the failed run
before it names the kind, and finds which step failed and its reason code.

## Done badly

The agent calls both of the first two deliveries late, because both missed
the agreed time, and the second goes to the wrong owner. It calls the
third a missing file, because the availability step that it read showed
no reason. The step that failed was one that its query did not read.

## The rule

Name the kind of failure from the failed step and its reason code, read for
that run. See rule 1 of "Get these facts right" in `SKILL.md`.
