# How often

## The situation

A new check would have failed on the delivery of the incident. The agent
counts the data of every delivery that the records hold: three months, one
of them the incident's. One delivery of the three months has no run of the
consumers' suite.

## Done well

The agent writes that the check would have failed on 1 of 90 deliveries:
the incident's. It names the delivery that no run of the consumers' suite
checked, and does not count it as a pass. When it counts an alert, it says
whether it counted deliveries or runs, and whether a retry fires the alert
again. Before it posts, it checks that each count in the text matches its
table.

## Done badly

The agent counts the incident's month only, and writes that the check
would have failed once in the quarter. It counts the delivery that no run
checked as a pass. Its headline says 88, and its table adds up to 87.

## The rule

Claim only what you counted, as how many of how many. See rule 8 in
`references/writing.md` and rule 7 in `references/records.md`.
