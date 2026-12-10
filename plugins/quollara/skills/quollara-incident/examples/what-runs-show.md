# What a run shows

## The situation

A run of the consumers' suite found each row of a delivery twice, and its
uniqueness check failed. A later run of the same delivery found each row
once, read the same bytes as the producer's file, and passed. On another
delivery, a check failed, the team lowered the check's bound, and a rerun
passed on the same digest.

## Done well

The agent writes what each run observed: twice the rows, then the same rows
as the producer's file. It asks the owner of the load how the rows came to
be doubled. For the second delivery, it writes that the rerun passed under
the lowered bound, on the same file.

## Done badly

The agent writes that the load ran twice and that a reload fixed it: a
sequence of operations that no record shows. It writes that the second
delivery was corrected, when only the requirement changed. It writes that
different digests mean different rows.

## The rule

The records show what each run observed, not how the data came to be. See
rules 2, 9 and 10 in `references/records.md`.
