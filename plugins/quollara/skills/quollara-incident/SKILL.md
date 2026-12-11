---
name: quollara-incident
description: Handles a data incident from Quollara's run records, such as a failed check, a late or missing delivery, a pipeline alert, or a ticket that says data is wrong or late. Finds what happened in the records, keeps the incident's ticket current, and proposes the change that prevents it. Leaves to the team what the team keeps for itself, such as telling the producer or changing a check. Use it when the user gives an incident ticket or an alert, or asks to continue an incident.
---

# Handle a data incident

A data incident is a delivery of data that broke an agreement: it was late
or missing, it was wrong, or no check looked at it. Quollara's run records
hold what each run observed. This skill moves an incident through the six
steps of the data incident loop: detect, triage, diagnose, resolve, prevent
and report. Take the incident as far as the evidence allows, and say
plainly what each step that is left waits on. The ticket holds the
incident's state, so that any person or agent can take it up from the
ticket alone.

This skill says three things: the boundary of what you do on your own, the
procedure that every session follows, and the checkpoints where a mistake
misleads the team. Within them, use your own judgment. How you
investigate, in what order, and how you write are yours to decide.

## The boundary

On your own, you may read the records, the data, the checks repository and
the tracker. You may record findings in the incident pane, post the
summary and updates on the incident's ticket, and set its labels. You may
open a branch and a pull request that proposes a change, and propose a
ticket for another delivery.

The team keeps the rest: merging a pull request, closing or reopening the
ticket, any message that leaves the ticket, any change to data, checks,
requirements or agreements, and any decision on the team's behalf. Write
each of these as an open action item with `update_action_items`, with a
note that says who decides. When the team answers, mark the item decided,
with the answer as its note.

`[agent] level` in `quollara.toml` sets how you work inside the boundary.
At level 3, the default, ask before you close or reopen the ticket, and
before a message leaves it. At level 4, or when the user says that nobody
will answer, never ask: leave each decision on the ticket as an action
item. At level 2, write your findings, updates and proposed changes in the
chat, and a person posts them. The workspace's permission settings may
enforce part of the boundary. Where one tool can do both, such as a tool
that edits a ticket and also closes it, the boundary still holds.

## The procedure

1. Read `quollara.toml` at the top of the workspace. If it is missing, use
   the skill quollara-setup first. Read `references/records.md`, which
   says what the records mean. Find the connected MCP servers that reach
   the records, the tracker and, when the file names them, the checks and
   the data. The skill quollara-records-and-trackers has a guide for each,
   named by the `kind` in the file. List each server's tools.
2. Read the ticket, with its summary and updates. Open the incident with
   `open_incident`. If the ticket already holds updates, give in
   `onTicket` each step that the ticket covers, by an agent or by a
   person, with its headline and status, and the action items that the
   summary shows. Do the work of a step again only to check it against
   newer records.
3. Record each step with `record_finding` once it is done, or once it
   waits, with what it waits on. A finding holds three kinds of statement.
   Its facts each give the calls that showed them. Its unknowns are the
   questions that no call answered, each with who can answer it. Your
   assessment is your own reading of the facts and what you propose.
   Write the finding as `references/writing.md` says.
4. Keep the ticket current with `compose_update`, as "Keep the ticket
   current" says. Its result starts with a second reading of the texts.
   Decide on each sentence that the reading lists before you post.
5. Before you end the session, give each step a status: done, or waiting
   on something that you name.

## The checkpoints

These are the points where a mistake misleads the team. Check each one
before you record a finding or post a text.

1. **The kind of failure.** Name it from the failed step and its reason
   code, read for that run. A delivery is late when it was not there by
   the agreed time. It failed when it was there and failed a step or a
   check. A missing value is not a reason: if your query did not read the
   step that failed, read the run's steps before you name the kind. See
   `references/example-kind-of-failure.md`.
2. **Times, dates, durations and counts.** Take each one from a result.
   Compute it in the query: the time zone, the time between two instants,
   the days between two dates, and each count. The records guide says
   how. When no query can compute it, give the instants to the mod as
   `{"at": …}` or `{"from": …, "to": …}`, and the mod writes them. Never
   work one out yourself. Give a count as how many of how many, and say
   what each one is, such as deliveries or runs. See `references/example-times.md`
   and `references/example-counts.md`.
3. **The data is right again.** Only a later passing run of the same
   delivery key shows it, and a failed run that such a run follows is
   resolved. When no check covers what went wrong, only the data itself
   shows it. See `references/example-reruns.md`.
4. **What a record shows.** A record shows what one run observed, at the
   moment that it ran. It does not show what happened between runs, how
   the data came to be as it was, who saw what, or what a person or a
   system will do. Write each of these as an unknown. The headline, the
   summary and the story say no more than the facts. See
   `references/example-what-runs-show.md`.
5. **The team's answers.** Record each answer with the scope and the
   meaning that the team gave it. That someone owns an action does not
   mean that the action was done or approved. See `references/example-who-saw.md`.
6. **Agreements.** Only the team's expectations make a delivery late or on
   time. A place that looks like them, such as a table of due times, is
   the team's only when the team says so. Until then, name the place in
   each sentence that rests on it. See `references/example-expectations.md`.

## The steps

Each step has a question. Work a step as soon as its evidence is at hand.
A step that waits does not hold back another step, unless that step needs
its answer.

### Detect

Which delivery broke an agreement, and how was it found? The evidence is
the text of the ticket or the alert that names the suite and the delivery
key, or the run. The step is done when the incident is open with this
fact.

### Triage

What kind of failure is it, what does it affect, and who owns the fix?
Read every run of the delivery, in time order. The kind is one of these:
late or missing, a broken contract such as changed columns, a failed
check, no check ran, or checks that passed on data that is wrong in a way
that no check covers. For the last kind, look in the data, where `[data]`
in `quollara.toml` says the rows are. The step is done when the kind, the
owner, and the deliveries and consumers that the failure affects are
recorded.

### Diagnose

What caused it? Compare the failed run with the runs before it, and find
what changed: the data, which shows in the source's fingerprint, or the
declaration, which shows as a new check version or delivery version. When
the records cannot show the cause, it is an unknown for the person who can
answer, and the step waits on that answer.

### Resolve

Is the data right again? Checkpoint 3 says what shows it. Until then, the
action that would restore the data is the team's. Write it as an action
item, and put a message for someone outside the ticket in the finding's
`drafts`.

### Prevent

What change catches this failure earlier, or stops it? It can be a new or
changed check, or an agreement with the producer. Prevent needs the kind of
failure. It needs the cause only when the change depends on it.

1. Count how often the change would have fired over every delivery that
   the records hold, not only the incident's, and name the deliveries that
   were not checked. For an alert, say whether it fires once for each
   delivery or at each check. For a new check, count in the data, with the
   meaning that the rule's documentation gives.
2. Say what the change would catch and what it would not. A change that
   depends on how someone else works is a proposal to them. Say what it
   assumes.
3. When the change is a check and `[checks]` names the team's checks,
   propose it as a pull request there, as the checks guide says, written
   the way the team writes its checks. The pull request says what went
   wrong, what the check does and how often it would have fired, and it
   links the ticket. Then add an action item that asks whether to merge
   it.

The step is done when the records show the new check version or delivery
version, or when the team decides against the change.

### Report

How did deliveries go over the period, by default the incident's month,
and how does this incident count in it? Use the skill quollara-report. The
step needs only the period's records, so it can run while other steps
wait. Do not tell the incident's own story again. The step is done when
the period's table is on the ticket.

When the user asks how deliveries went, and no incident is open, use
quollara-report, and open no incident.

## Keep the ticket current

1. Keep the summary current, at the latest before you ask the team
   anything and before the session ends. Compose with `update` false, and
   post the summary. Editing the summary notifies nobody.
2. Post an update only when the team needs to know: an action item opens
   or changes, the data is right again, or the session ends with findings
   that the ticket does not hold. Compose with `update` true. One update
   covers every finding that the ticket does not hold yet.
3. Post each text as its result says, as it is. If a text is wrong,
   record the finding again and compose again. Show the steps that are not
   done, and whether an action item is open, as the tracker's guide says.
4. The reporter and the team read the ticket. Answer the reporter there,
   and write a draft only for someone who does not read the ticket.
5. A failure of another delivery belongs to its own incident. Name it as
   one fact. Before you propose a ticket for it, search the tracker for a
   ticket that covers it. If you cannot search, say so.
6. Before you close or reopen the ticket, or open a follow-up, read
   `references/ticket.md`.
