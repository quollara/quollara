# The ticket convention

The ticket holds the incident's state, so that any person or agent can take
the incident up from it. This convention is the same for every tracker. The
tracker's guide in quollara-records-and-trackers says how to do each part
in that tracker.

## What the ticket holds

The ticket holds one summary and a list of updates. The summary tells the
incident so far as a short story, gives each step that started with its
status, and gives the action items. It is the first thing that a reader of the ticket sees, where the
tracker's guide says. Keep one summary, and bring it up to date before you ask the team anything and before the session ends. An
update leads with its news, then tells each step that it covers in full,
with the changed action items. Post an update only when the team needs to know: an action item opens or
changes, the data is right again, or the session ends with findings that
the ticket does not hold. Each text stands on its own and never points to
another, because a post can fail.

An action item is open while it waits on the team, and decided once the
team answers. Its note says where it stands, such as who decides, or the
team's answer.

The ticket also shows each step that is not done, and whether an action
item is open, in the tracker's own way, such as labels or a state. Show
every step that is not done, not only the first: several steps can wait at
once, and a later step can be done while an earlier one waits.

## When to post, and when to ask

The level in `quollara.toml` decides; quollara-incident describes the
levels. Posting updates, editing the summary, and showing the steps that are not done and the
open action items keep the ticket current. At the default level, do them
without asking, and ask before you close or reopen the ticket. When nobody
will answer, never ask. Keep the ticket current, leave the ticket open, and
leave each decision as an action item.

## When to close

Close the ticket only when no action item is open. If an item is still
open, and the team wants to close the incident, first move the item to a
follow-up ticket:

1. Search the tracker for an open ticket about the same delivery or the
   same question. If there is one, move the item there, and link it. If
   you cannot search the tracker, say so before you propose a new ticket.
2. Otherwise, open the follow-up ticket. Write it for a reader who never
   saw the incident: the background in two sentences, each open action
   item with who decides it, what the incident already decided, and when
   the follow-up is done.
3. Link the follow-up from the incident, and the incident from the
   follow-up.
4. Mark the action item decided, with a note that says where it went.
   Compose and post the update, and then close the ticket.

Close the ticket in the same write that brings its summary up to date, so
that the closed ticket never says that it waits. If the close waits on the
team's review, write that summary with the close, not before it.

A ticket that the team closes as already resolved, or as not to be acted
on, follows the same rule.
