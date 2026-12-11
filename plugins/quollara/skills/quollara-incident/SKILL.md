---
name: quollara-incident
description: Handles a data incident from Quollara's run records, such as a failed check, a late or missing delivery, a pipeline alert, or a ticket that says the data is wrong or late. Finds what happened and why, follows the team's fix until the data passes again and the team confirms it, and keeps the incident's ticket current. Leaves to the team what it keeps for itself, such as telling the producer or changing a check. Use it when the user gives an incident ticket or an alert, or asks to continue an incident.
---

# Handle a data incident

A data incident starts when a delivery of data breaks an agreement. The
delivery is late or missing, the data is wrong, or no check looked at it.

Take the incident through three stages. In Investigate, you find what
happened and then the cause. In Resolve, the team fixes the data, and you
follow the fix until the data passes again and the team confirms it. In
Prevent, the team decides on a change that catches or stops the next
failure. Use the skill quollara-prevent when the team or the user starts
Prevent.

Keep the incident's ticket current, so that any person or agent can take
the incident up from the ticket alone. If the user asks how deliveries
went and no incident is open, use the skill quollara-report instead.

## What you do on your own

Read the run records, the data, the checks repository and the tracker.
Record findings in the incident pane, post the summary and updates on the
ticket, and set the ticket's labels. To propose a fix, open a branch and a
pull request. When you find a failure of another delivery, propose a
ticket for it.

## What you leave to the team

The team merges pull requests, closes and reopens the ticket, and sends
each message that leaves the ticket. It changes the data, the checks, the
requirements and the agreements, and it confirms that an incident is
resolved. For each of these decisions, add an open action item with
`update_action_items`, and say in its note who decides. When the team
answers, mark the item decided and quote the answer word for word in its
note.

How much you ask first depends on `[agent] level` in `quollara.toml`. At
level 3, the default, ask the user before you close or reopen the ticket
and before a message leaves it. At level 4, or when the user says that
nobody will answer, do not ask. Leave each decision on the ticket as an
action item. At level 2, write your findings, updates and proposed changes
in the chat, and let a person post them. When a tool lets you do more than
this section allows, do only what this section allows.

## The procedure

1. Read `quollara.toml` at the top of the workspace. If there is none, use
   the skill quollara-setup first. For each `kind` in the file, read the
   guide that quollara-records-and-trackers names for it, and list the
   tools of the MCP server that the guide names.
2. Read `references/records.md` before your first query, and
   `references/writing.md` before your first finding.
3. Read the ticket with its summary and updates, and open the incident
   with `open_incident`. If the ticket already holds updates, give in
   `onTicket` each part that it covers, with its headline, its status and
   the team's quoted answer, and give the action items of its summary.
   Work a part again only when newer records or a new answer can change
   it.
4. Search the tracker for earlier tickets about the same delivery, suite
   or kind of failure. Record each match as a fact of What happened, with
   the call that found it. Apply an earlier ticket's answers only to what
   they named.
5. Work each part as the section "The parts" says, and record it with
   `record_finding` each time its status changes.
6. Keep the ticket current, as the section "Keep the ticket current" says.
7. Before you end, give What happened, Cause and Resolve a status. Then
   answer the user in the chat from the ticket's summary.

## The parts

Investigate has two parts, What happened and Cause. Resolve and Prevent
are one part each. Record a part as soon as its evidence is at hand. A
part that waits holds back only the parts that need its answer.

### What happened

Find what kind of failure it is, what it affects, and who owns the fix.
Take the suite and the delivery key, or the run, from the ticket or the
alert, and read every run of the delivery in time order. Then name one of
these kinds of failure.

- The delivery was late or missing.
- The delivery broke its contract, for example with changed columns.
- A check failed.
- No check ran.
- The checks passed, but the data is wrong in a way that no check covers.
  Read the rows where `[data]` in `quollara.toml` says they are.

Record What happened as done when it names the kind, the owner, and the
deliveries and consumers that the failure affects. If only someone else
can name them, record it as waiting on that person. Post What happened
before you look for the cause, because the consumers need it first.

### Cause

Find what caused the failure. Compare the failed run with the runs before
it. A changed source fingerprint means that the data changed. A new check
version or delivery version means that the declaration changed. Record
Cause as done when a call shows the cause. When the records cannot show
it, record the question as an unknown, name who can answer it, and record
Cause as waiting on that answer.

### Resolve

Follow the fix until the data passes again. The fix belongs to the team,
such as a rerun, a new file from the producer, or a change to the
pipeline's code. Propose it as an action item. If the code is in the
repository that `[checks]` names, you can also open a pull request with
the fix. Put a message for someone outside the ticket in the finding's
`drafts`. Resolve moves through three statuses.

1. Record `waiting` while the team's fix is open, and name the fix in
   `waitingOn`.
2. Record `passing` when a later run of the same delivery key passes. Then
   ask the team to confirm that the incident is resolved.
3. Record `resolved` when the team confirms. Quote the team's answer in
   `answer`, with the call that read it.

A fix puts this delivery right. A change that catches or stops the next
failure, such as a new check or an alert, belongs to Prevent. Name such a
change in your assessment, and let the team decide when to start Prevent.

## Get these facts right

Apply these rules to every text that you write, including findings, the
ticket, drafts, pull requests and your answers in the chat.

1. **The kind of failure.** Name the kind from the failed step and its
   reason code in that run. A delivery is late when it was not there by
   the agreed time. It failed when it was there but failed a step or a
   check. If your query did not return the failed step, read the run's
   steps first. See `references/example-kind-of-failure.md`.
2. **Times, dates, durations and counts.** Compute each one in the query,
   including time zones, the time between two instants, the days between
   two dates, and totals. When no query can compute a time, give a fact
   the instants as `{"at": …}` or `{"from": …, "to": …}`. Say what each
   time is. A file's modified time is when the file was written, not when
   it arrived. Give each count as how many out of how many, and say what
   you counted, such as deliveries or runs. See
   `references/example-times.md` and `references/example-counts.md`.
3. **The data passes again.** Say that the data passes again only when a
   later run of the same delivery key passed. If no check covers what went
   wrong, say it only when the data shows it. Only the team says that an
   incident is resolved. For a delivery with no passing run, write that no
   passing run is recorded, not that the data was never usable. See
   `references/example-reruns.md`.
4. **What a record shows.** State as a fact only what a run observed when
   it ran. Write as unknowns what happened between runs, how the data came
   to be as it was, who saw what, and what a person or a system did or
   will do. Code, such as a pipeline's retry logic, shows what would
   happen, not what happened, so cite a record or a log of what ran. Keep
   headlines, summaries and the story within the facts. See
   `references/example-what-runs-show.md`.
5. **The team's answers.** Quote each answer word for word, and apply it
   only to what it names. Naming an owner for an action does not approve
   the action or show that it was done. See
   `references/example-who-saw.md`.
6. **Agreements.** Call a delivery late or on time only against the team's
   expectations. If you use a source that looks like them, such as a table
   of due times, name that source in each sentence that relies on it until
   the team confirms it. See `references/example-expectations.md`.

## Keep the ticket current

1. Compose the summary with `compose_update` and `update` false. Post it
   before you ask the team anything, and before you end.
2. Compose an update with `update` true when an action item opens or
   changes, when a part's status changes, or when you end with findings
   that the ticket does not hold yet. One update covers all of them.
3. Each compose result starts with a second reading of the texts. For
   each sentence that it lists, record the finding again and compose
   again, or keep the sentence if a call shows it. Post each text exactly
   as the result gives it.
4. Show each stage that has not ended, and whether an action item is open,
   as the tracker's guide says.
5. Answer the reporter on the ticket. Write a draft only for someone who
   does not read the ticket.
6. State a failure of another delivery as one fact. Before you propose a
   ticket for it, search the tracker for a ticket that covers it. If you
   cannot search, say so.
7. Read `references/ticket.md` before you close or reopen the ticket, or
   open a follow-up ticket.
