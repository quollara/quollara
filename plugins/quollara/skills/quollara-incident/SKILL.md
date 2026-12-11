---
name: quollara-incident
description: Handles a data incident from Quollara's run records, such as a failed check, a late or missing delivery, a pipeline alert, or a ticket that says data is wrong or late. Finds what happened in the records, keeps the incident's ticket current, and proposes the change that prevents it. Asks a person only for what the team keeps for itself, such as telling the producer or changing a check. Use it when the user gives an incident ticket or an alert, or asks to continue an incident.
---

# Handle a data incident

A data incident is a delivery of data that broke an agreement: it was late
or missing, it was wrong, or no check looked at it. Quollara's run records
hold what each run observed. This skill moves an incident through the six
steps of the data incident loop: detect, triage, diagnose, resolve, prevent
and report. It keeps the incident's ticket current, so that any person or
agent can take the incident up from the ticket alone.

The records are the evidence. Every fact of a finding is what a call that
you made showed: a record, the ticket, the data, or a file. Each fact
cites the calls that showed it, and the pane and the ticket show them
beside it. What no call showed, such as why a producer was late or what a
person saw, is not a fact: it is a question that someone can answer.
Your own reading of the facts, and what you propose, is your assessment.
Never fill a gap with what usually happens.

## Before the first step

1. Read `quollara.toml` at the top of the workspace. If it is missing, use
   the skill quollara-setup first.
2. Read `references/records.md`. It says what the records mean.
3. Find the connected MCP servers that reach the records and the tracker,
   and, when `quollara.toml` names them, the team's checks and the data.
   The skill quollara-records-and-trackers has a guide for each, named by
   the `kind` in `quollara.toml`. List each server's tools.
4. Read the ticket, with its summary and updates, with the tracker's server.
5. Open the incident with `open_incident`. If the ticket already holds
   updates, give in `onTicket` every step that the ticket covers, in its
   summary or in any comment, by an agent or by a person, with its
   headline and its status, and the action items that the summary shows,
   each with its state and note. Then continue from there. Do the work of
   a step again only to check it against newer records.

## The steps

Each step has a question to answer, and says when it is done and what it
can wait on. Detect comes first. Triage and Diagnose need it. Resolve and
Prevent need Diagnose, and can run side by side. Report comes last. Work
each step whose evidence is at hand.

When a step is done, or when it waits, record its finding with
`record_finding`, with its status: done, or waiting with what it waits
on, such as the team's answer or a passing run. The pane and the ticket
show each step's status as you give it. A finding holds three kinds of
statement: its facts, each with the calls that showed it; its unknowns,
the questions that no call answered, each with who can answer it; and
your assessment. Write the finding as `references/writing.md` says.

The team keeps some decisions for itself, such as telling the producer or
changing a check. When a step needs one, write it as an open action item
with `update_action_items`, with a note that says who decides. When the
team answers, mark the item decided, with the answer as its note, and
continue the step.

### Detect

The question: which delivery broke an agreement, and how was it found?
Find the suite and the delivery key, or the run, that the ticket or the
alert names, and cite the call that read the text that names it. The
step is done when the incident is open with this starting fact.

### Triage

The question: what kind of failure is it, and what does it affect? Read
every run of the delivery, in time order. The kind is one of these: the
delivery was late or missing, it broke its contract (for example its
columns), it failed a check, no check ran, or its checks passed but the data
is wrong in a way that no check covers. For the last kind, the records
cannot show what is wrong: find it in the data, where `[data]` in
`quollara.toml` says the dataset's rows are. Find the other deliveries and
the consumers that the failure affects, and who owns the fix. The step is
done when the kind, the owner, and the affected deliveries and consumers are
recorded.

### Diagnose

The question: what caused it? Compare the failed run with the runs before
it. Find what changed: the data, the source that the run read, or the
declaration, which shows as a new check version or delivery version. State
the cause with facts from the records: the run, the step, the reason code,
the check and its version, and the source's fingerprint. If the records
cannot show the cause, say so, and name who can answer. The step is done
when the cause is stated with these facts, or the question is an action
item.

### Resolve

The question: is the data right again? Look for a later run of the same
delivery key that passed. If there is none, write the action that would
restore the data as an action item: the producer delivers the data again, a
fix, or a changed requirement. Never take that action yourself. If the
action is a message, such as a question to the producer, put a draft in
the finding's `drafts`. The step is done when the records show a passing
run for the same delivery key. Until then, the step waits on that run, or
on the team's action. When no check covers what went wrong, a passing run does not show
that the data is right: look at the data itself. Then the step is done
when the data is right, or when the team decides to keep the data as it
is.

### Prevent

The question: what change catches this failure earlier, or stops it? The
change can be a new check, a changed check, or an agreement with the
producer.

1. Count how often the change would have fired on past deliveries, for
   each delivery key, over every delivery that the records hold, not only
   the incident's: say how many of how many, and name the deliveries that
   were not checked. For an alert, say whether it fires once for each
   delivery, or again at each later check of the same delivery. For a
   changed check, the records hold what the check observed. For a new
   check, nothing observed it yet: count in the data, with the meaning that
   the rule's documentation gives. If `quollara.toml` names no data for the
   dataset, say that the count is missing.
2. Say what the change would catch or stop, and what it would not. A
   change that depends on how someone else works, such as the way the
   producer writes its files, is a proposal for them: say that it works
   only if their process is as you assume, and ask them.
3. When the change is a check, and `[checks]` in `quollara.toml` names the
   team's checks, propose the change as a pull request there, as the
   checks guide says. Write it the way the team writes its other checks,
   and as small as it can be. The pull request says what went wrong, what
   the check does, and how often it would have fired, and it links the
   ticket.
4. Write the change as an open action item. For a pull request, the item
   asks whether to merge it, and its note links it. Never merge the pull
   request: the merge is the team's decision.

Prevent can start once Diagnose is done, while Resolve waits, and its
pull request can open.

The step is done when the team has made the change, and the records show
the new check version or delivery version. Report comes after it. If the
team decides against the change, mark the item decided with the team's
answer, and the step is done.

### Report

The question: how did deliveries go over the period that the team asks
about, and how does this incident count in it? Answer with the skill
quollara-report, for the period of the incident, such as its month. It says
where to find the team's expectations, and how to read the records. The
incident's own story is in the steps before: do not tell it again. The step
is done when the period's table is on the ticket.

When the user asks how deliveries went, and no incident is open, use
quollara-report. Open no incident for the question.

## Ask, or act

`[agent] level` in `quollara.toml` says what you do on your own; the
default is 3. At every level, work each step whose evidence is at hand,
and stop when every step that is left waits. At level 3, post findings and updates, and show the step and
the open action items, without asking. Ask before you close or reopen the
ticket. At level 4, or when the user says that nobody will answer, never
ask. Keep the ticket current in the same way, leave it open, and leave
every decision as an action item.

At every level, the team keeps for itself each decision that changes data,
a check, a requirement, or anything outside the ticket. Record such a
decision as an open action item, and mark it decided when the team
answers. A pull request only proposes a change: at levels 3 and 4, open it
without asking, and leave the merge to the team. At level 2, write the
change and the pull request's text in the chat, and a person opens it.

## Keep the ticket current

1. Keep the ticket's summary current, at the latest before you ask the
   team anything and before the session ends: call
   `compose_update` with `update` false, and post the summary. Editing the
   summary notifies nobody.
2. Post an update only when the team needs to know, because each comment
   takes the team's attention. The team needs to know when an action item
   opens or changes, when the data is right again, and when the session
   ends with findings that the ticket does not hold. Then call
   `compose_update` with `update` true. One update covers every finding
   that is not on the ticket yet.
3. Post the texts that it returns, as its result says, with the tracker's
   MCP server. Post them as they are: never retype the evidence. If a text
   is wrong, record the finding again, and compose again.
4. Show the incident's step, and whether an action item is open, as the
   tracker's guide says.
5. The reporter and the team read the ticket. Answer the reporter there,
   in the summary and the updates. Write a draft only for someone who
   does not read the ticket, such as the producer.
6. A finding about another delivery belongs to its own incident. Name it
   as one fact in the finding that found it. Before you propose a ticket
   for it, search the tracker for a ticket that covers it. If you cannot
   search the tracker, say so, and leave the question to the team.
7. Before you close or reopen the ticket, or open or propose a follow-up,
   read `references/ticket.md`.

## Examples

The folder `examples/` shows tasks done well and done badly, and the rule
behind each. Read the one that matches your task:

| Before you | Read |
| --- | --- |
| Say that a delivery is still broken | `examples/reruns.md` |
| Call a delivery late | `examples/late-or-failed.md` |
| Rest a finding on a place that looks like the team's expectations | `examples/expectations.md` |
| Post after a session that finished several steps | `examples/several-steps.md` |
| Close a ticket | `examples/closing.md` |
| Give a time of the delivery, or call it late | `examples/times.md` |
| Give a count, or how often a change would have fired | `examples/counts.md` |
| Say how the data came to be wrong | `examples/what-runs-show.md` |
| Say who saw the data, what another system shows, or what the team decided | `examples/who-saw.md` |
