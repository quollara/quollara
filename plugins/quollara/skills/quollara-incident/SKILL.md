---
name: quollara-incident
description: Handles a data incident from Quollara's run records, such as a failed check, a late or missing delivery, a pipeline alert, or a ticket that says data is wrong or late. Finds what happened in the records, keeps the incident's ticket current, and proposes the change that prevents it. Leaves the team's decisions, such as telling the producer or changing a check, to the team. Use it when the user gives an incident ticket or an alert, or asks to continue an incident.
---

# Handle a data incident

A data incident is a delivery of data that broke an agreement: it was late
or missing, it was wrong, or no check looked at it. Take the incident
through the six steps of the data incident loop as far as the evidence
goes: detect, triage, diagnose, resolve, prevent and report. Work a step as
soon as its evidence is at hand, in any order. Keep the ticket so that any
person or agent can take the incident up from the ticket alone.

## What you do on your own

Read the records, the data, the checks repository and the tracker. Record
findings in the incident pane. Post the summary and updates on the
incident's ticket, and set its labels. Open a branch and a pull request
that proposes a change. Propose a ticket for a failure of another delivery.

## What you leave to the team

The team merges pull requests, closes and reopens the ticket, and sends
each message that leaves the ticket. The team changes data, checks,
requirements and agreements, and makes each decision on its own behalf.
For each of these, add an open action item with `update_action_items`, and
name in its note who decides. When the team answers, mark the item
decided, and quote the answer word for word in its note.

Read `[agent] level` in `quollara.toml`. At level 3, the default, ask the
user before you close or reopen the ticket, and before a message leaves
it. At level 4, or when the user says that nobody will answer, never ask:
leave each decision on the ticket as an action item. At level 2, write
your findings, updates and proposed changes in the chat, for a person to
post. When a tool can do more than this section allows, do only what this
section allows.

## The procedure

1. Read `quollara.toml` at the top of the workspace. If it is missing, use
   the skill quollara-setup first. For each `kind` in the file, read the
   guide that the skill quollara-records-and-trackers names, and list the
   tools of the MCP server that the guide names.
2. Read `references/records.md` before your first query.
3. Read the ticket, with its summary and updates. Open the incident with
   `open_incident`. When the ticket already holds updates, give in
   `onTicket` each step that the ticket covers, with its headline and
   status, and the action items of its summary. Do a step again only to
   check it against newer records.
4. Record a step with `record_finding` when it is done, or when it waits,
   and name what it waits on. Read `references/writing.md` before your
   first finding.
5. Keep the ticket current, as the section "Keep the ticket current" says.
6. Before you end the session, give each step a status: done, or waiting
   on something that you name. Then answer the user in the chat from the
   ticket's summary.

## Get these facts right

Apply these rules to each text that you write: findings, the ticket,
drafts, pull requests and your answers in the chat.

1. **The kind of failure.** Name it from the failed step and its reason
   code, read for that run. A delivery is late when it was not there by the
   agreed time. It failed when it was there and failed a step or a check.
   When your query did not return the failed step, read the run's steps
   before you name the kind. See `references/example-kind-of-failure.md`.
2. **Times, dates, durations and counts.** Compute each one in the query:
   the time zone, the time between two instants, the days between two
   dates, and each total. When no query can compute a time, give the
   instants to the mod as `{"at": …}` or `{"from": …, "to": …}`. Name what
   each time is: a file's modified time is when it was written, not when
   it arrived. Give a count as how many of how many, and name what you
   counted, such as deliveries or runs. See `references/example-times.md`
   and `references/example-counts.md`.
3. **The data is right again.** Say so only when a later run of the same
   delivery key passed. When no check covers what went wrong, say so only
   when the data shows it. For a delivery with no passing run, write that
   no passing run is recorded, not that the data was never usable. See
   `references/example-reruns.md`.
4. **What a record shows.** Write as a fact only what a run observed when
   it ran. Write as unknowns what happened between runs, how the data came
   to be as it was, who saw what, and what a person or a system did or will
   do. Code, such as a pipeline's retry logic, shows what would happen, not
   what happened: cite a record or a log of what ran. Keep the headline,
   the summary and the story within the facts. See
   `references/example-what-runs-show.md`.
5. **The team's answers.** Quote each answer word for word, and apply it
   only to what it names. An owner of an action is not an approval of it,
   and not a sign that it was done. See `references/example-who-saw.md`.
6. **Agreements.** Call a delivery late or on time only against the team's
   expectations. When you use a place that looks like them, such as a table
   of due times, name that place in each sentence that rests on it, until
   the team confirms it. See `references/example-expectations.md`.

## The steps

Each step has a question and a point where it is done. A step that waits
holds back only the steps that need its answer.

### Detect

Which delivery broke an agreement, and how was it found? Take the suite
and the delivery key, or the run, from the ticket or the alert. The step is
done when the incident is open with this fact.

### Triage

What kind of failure is it, what does it affect, and who owns the fix?
Read every run of the delivery, in time order. Name one kind: late or
missing, a broken contract such as changed columns, a failed check, no
check ran, or checks that passed on data that is wrong in a way that no
check covers. For the last kind, read the data where `[data]` in
`quollara.toml` says the rows are. The step is done when the kind, the
owner, and the deliveries and consumers that the failure affects are
recorded.

### Diagnose

What caused it? Compare the failed run with the runs before it. A changed
source fingerprint shows changed data. A new check version or delivery
version shows a changed declaration. When the records cannot show the
cause, record it as an unknown for the person who can answer, and let the
step wait on that answer.

### Resolve

Is the data right again? Rule 3 of "Get these facts right" says what shows
it. Until then, add the action that would restore the data as an action
item, and put a message for someone outside the ticket in the finding's
`drafts`.

### Prevent

What change catches this failure earlier, or stops it? Propose a new or
changed check, or an agreement with the producer. Prevent needs the kind
of failure. It needs the cause only when the change depends on it.

1. Count in a query how often the change would have fired over every
   delivery that the records hold, not only the incident's, and name the
   deliveries that no run checked. For an alert, say whether it fires once
   for each delivery or at each check. For a new check, count in the data,
   with the meaning that the rule's documentation gives.
2. Say what the change would catch, what it would miss, and what it
   assumes. Write a change that depends on how someone else works as a
   proposal to them.
3. When the change is a check and `[checks]` names the team's checks, open
   a pull request there as the checks guide says, written the way the team
   writes its checks. Say in it what went wrong, what the check does and
   how often it would have fired, and link the ticket. Then add an action
   item that asks whether to merge it.

The step is done when the records show the new check version or delivery
version, or when the team decides against the change.

### Report

How did deliveries go over the period, by default the incident's month,
and how does this incident count in it? Use the skill quollara-report.
Work the step as soon as the period's records are there, while other steps
wait. Do not tell the incident's own story again. The step is done when the
period's table is on the ticket.

When the user asks how deliveries went, and no incident is open, use
quollara-report, and open no incident.

## Keep the ticket current

1. Compose the summary with `update` false, and post it before you ask the
   team anything and before the session ends.
2. Compose an update with `update` true, and post it when an action item
   opens or changes, when the data is right again, or when the session ends
   with findings that the ticket does not hold. One update covers every
   finding that the ticket does not hold yet.
3. Read the second reading at the start of each compose result. For each
   sentence that it lists, record the finding again and compose again, or
   keep the sentence when a call shows it. Post each text as the result
   gives it.
4. Show each step that is not done, and whether an action item is open, as
   the tracker's guide says.
5. Answer the reporter on the ticket. Write a draft only for someone who
   does not read the ticket.
6. Name a failure of another delivery as one fact. Before you propose a
   ticket for it, search the tracker for a ticket that covers it. When you
   cannot search, say so.
7. Read `references/ticket.md` before you close or reopen the ticket, or
   open a follow-up.
