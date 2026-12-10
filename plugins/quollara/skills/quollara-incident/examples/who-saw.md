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
anybody received it. It writes the data owner's decision for the rerun of
1 January, as the owner gave it, and asks whether the bound applies to
later deliveries too. It writes that the duty engineer handles the rerun,
and keeps the rerun open as an action item.

## Done badly

The agent writes that the consumers worked without the data all
morning, that the alert has cleared, and that nobody was alerted. It
writes that the lowered bound applies from 1 January on, a scope that the
owner never gave. It writes that the duty engineer's rerun will pass,
which nobody said.

## The rule

Say who saw what from where it was said, say what another system shows
only from that system, and give a decision the scope that the team gave
it. See rules 9, 10 and 11 in `references/writing.md`.
