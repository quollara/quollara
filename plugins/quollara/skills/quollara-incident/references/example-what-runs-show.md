# What a run shows

## The situation

A run of the consumers' suite found each row of a delivery twice, and its
uniqueness check failed. A later run of the same delivery found each row
once, read the same bytes as the producer's file, and passed. On another
delivery, a check failed, the team lowered the check's bound, and a rerun
passed on the same digest. On a third delivery, the checks did not find
the file in any run that day, and no later run exists.

## Done well

The agent writes what each run observed. The first run found twice the
rows, and the later run found the same rows as the producer's file. It asks the owner of the load how the rows came to
be doubled. For the second delivery, it writes that the rerun passed under
the lowered bound, on the same file. For the third, its headline says that
no run found the file, up to the time of the last run.

## Done badly

The agent writes that the load ran twice and that a reload fixed it. No
record shows that sequence of operations. It writes that the second
delivery was corrected, when only the requirement changed. It writes that
different digests mean different rows. Its headline for the third says
that the file never arrived, which no run can show.

## The rule

Write as a fact only what one run observed, at the moment that it ran. See
rule 4 of "Get these facts right" in `SKILL.md`.
