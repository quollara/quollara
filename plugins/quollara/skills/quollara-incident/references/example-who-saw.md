# Who saw it, and who decided

## The situation

The ticket's reporter writes that the dashboard showed no data for 1
January at 7:05 AM. A pipeline alert opened the ticket, and a later run of
the delivery passed. The team's data owner answers in a comment that the
lowered bound applies to the rerun of 1 January. Another team member
answers that the duty engineer handles the rerun of a day that no check
looked at.

## Done well

The agent writes that the reporter saw no data at 7:05 AM, and that the
later run passed. It asks whether the alert has cleared, and whether
anybody received it. It quotes the data owner's decision for the rerun of
1 January word for word, and asks whether the bound applies to
later deliveries too. It writes that the duty engineer handles the rerun,
and keeps the rerun open as an action item, with the duty engineer as its
owner.

## Done badly

The agent writes that the consumers worked without the data all
morning, that the alert has cleared, and that nobody was alerted. It
writes that the lowered bound applies from 1 January on, a scope that the
owner never gave. It writes that the duty engineer's rerun will pass,
which nobody said, and its summary says that the rerun is arranged, when
the team named only who handles it.

## The rule

Write each fact from what a call showed, for the time that it showed it.
Quote each answer of the team word for word, and apply it only to what it
names. See rules 4 and 5 of "Get these facts right" in `SKILL.md`.
