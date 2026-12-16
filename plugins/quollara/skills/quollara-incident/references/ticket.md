# The ticket convention

The ticket holds the incident's state, so that any person or agent can take
the incident up from the ticket alone. The convention is the same for every
tracker. The tracker's guide in quollara-records-and-trackers says how to
carry it out in that tracker.

## What the ticket holds

1. One summary, which is the first thing that a reader sees. It tells the
   incident so far as a short story, gives the status of each stage, and
   lists the action items.
2. Updates. Each update leads with its news. Then it tells in full each
   part that it covers, with the part's status and the action items that
   changed.
3. Action items. An item is open while it waits on the team, and decided
   once the team answers. Its note says where the item stands, such as who
   decides, or the team's answer quoted word for word.
4. A mark for each stage that has not ended, and a mark for an open action
   item, in the tracker's own way, such as labels or a state.

Each stage ends at a set point. Investigate ends when What happened and
Cause are done. Resolve ends when the team confirms that the incident is
resolved. Prevent shows only once a change is proposed, and ends when the
team agrees or declines.

Write each text so that it stands on its own. Never point to another text,
because any post can fail.

## How the summary reads

Write the summary in this order. The tracker's guide says how to mark each
piece in that tracker.

1. Title it "Incident summary".
2. Tell the story of the incident so far, in two to four sentences.
3. Under "Where it is", give one line for each stage, in the order
   Investigate, Resolve, Prevent, with its status in words.
4. Under "Action items", give each item's label, then its state and its
   note. Write "No action items." when there are none.
5. End with a short line that says that the agent keeps the summary
   current, and that the updates tell each part in full.

Write each stage's status in these words.

| Stage | Status |
| --- | --- |
| Investigate | not started; in progress; waiting on *who, for what*; done (when What happened and Cause are done) |
| Resolve | not started; waiting on *the fix*; data passes again, awaiting the team's confirmation; resolved: *the team's answer, quoted* |
| Prevent | not started; proposed, awaiting the team; agreed: *the team's answer, quoted*; declined: *the team's answer, quoted* |

## How an update reads

An update leads with its news, then tells each part that it covers.

1. Head the update with the part whose news leads, and its headline, such
   as "Cause, updated: the producer sent the file late". Add "updated"
   after the part's name only when the ticket told the part before. When
   only action items changed, head it "Action items, new or changed".
2. Give the leading part's summary, then its status on a line of its own.
3. Under "Action items, new or changed", give each item's label, state and
   note.
4. Give each other part that the update covers under its own heading, with
   its summary and status.
5. For each part, give its facts as labeled lines, each with the numbers
   of the calls that showed it. Then give its tables, then each unknown
   and who can answer it under "Not known yet", then your own reading
   under "Assessment".
6. Give each draft as a quote, under a heading that starts with "Draft"
   and names who it is for.
7. Give the evidence, folded where the tracker can fold text. Show each
   cited call with its number, what it read, and what it returned that the
   facts rest on, such as the query and its rows, or the file's name.
8. End with a line that names the time zone of the update's times.

## When to close the ticket

Close the ticket only when Resolve is resolved and no action item is open.
Prevent never keeps the ticket open, so a ticket can close with Prevent not
started or declined. If an item is still open, such as a proposed
prevention, and the team wants to close the incident, first move the item
to a follow-up ticket.

1. Search the tracker for an open ticket about the same delivery or the
   same question. If there is one, move the item there and link it. If you
   cannot search the tracker, say so before you propose a new ticket.
2. Otherwise, open a follow-up ticket for a reader who never saw the
   incident. Give the background in two sentences, each open action item
   with who decides it, what the incident already decided, and when the
   follow-up is done.
3. Link the follow-up from the incident, and the incident from the
   follow-up.
4. Mark the action item decided, with a note that says where it went. Then
   post the update, and close the ticket.

Close the ticket in the same write that brings its summary up to date, so
that a closed ticket never says that it waits. If the close waits on the
team's review, write that summary together with the close, not before it.
Follow the same rule when the team closes the ticket as already resolved,
or as not to be acted on.
