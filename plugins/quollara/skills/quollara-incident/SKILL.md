---
name: quollara-incident
description: Handles a data incident from Quollara's run records, such as a failed check, a late or missing delivery, a pipeline alert, or a ticket that says data is wrong or late. Investigates what happened and why, follows the team's fix until the data passes again and the team confirms it, and keeps the incident's ticket current. Leaves the team's decisions, such as telling the producer or changing a check, to the team. Use it when the user gives an incident ticket or an alert, or asks to continue an incident.
---

# Handle a data incident

A data incident is a delivery of data that broke an agreement. The
delivery was late or missing, it was wrong, or no check looked at it.

Track the incident in three stages, in the order Investigate, Resolve and
Prevent. You work Investigate. In it, find what happened, and then the
cause. The team works Resolve, which puts the data right. Propose the fix,
watch the records, and record the team's answer. The team decides
Prevent, which catches or stops the next occurrence. When the team or the
user starts Prevent, use the skill quollara-prevent.

Keep the ticket so that any person or agent can take the incident up from
the ticket alone.

## What you do on your own

Read the records, the data, the checks repository and the tracker. Record
findings in the incident pane. Post the summary and updates on the
incident's ticket, and set its labels. Open a branch and a pull request
that proposes a fix. Propose a ticket for a failure of another delivery.

## What you leave to the team

The team merges pull requests, closes and reopens the ticket, and sends
each message that leaves the ticket. The team changes data, checks,
requirements and agreements, confirms that an incident is resolved, and
makes each decision on its own behalf. For each of these, add an open
action item with `update_action_items`, and name in its note who decides.
When the team answers, mark the item decided, and quote the answer word for
word in its note.

Read `[agent] level` in `quollara.toml`. At level 3, the default, ask the
user before you close or reopen the ticket, and before a message leaves
it. At level 4, or when the user says that nobody will answer, never ask.
Leave each decision on the ticket as an action item instead. At level 2, write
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
   `onTicket` each part that the ticket covers, with its headline, status
   and the team's quoted answer, and the action items of its summary. Work
   a part again only to check it against newer records or a new answer.
4. Search the tracker for earlier tickets about the same delivery, suite
   or kind of failure. Record each match in What happened as a fact, with
   the call that read it. Apply an earlier ticket's answers only to what
   they named.
5. Record each part with `record_finding` when its status changes. Read
   `references/writing.md` before your first finding.
6. Keep the ticket current, as the section "Keep the ticket current" says.
7. Before you end the session, give What happened, Cause and Resolve a
   status. Then answer the user in the chat from the ticket's summary.

## Get these facts right

Apply these rules to each text that you write. This includes findings, the
ticket, drafts, pull requests and your answers in the chat.

1. **The kind of failure.** Name it from the failed step and its reason
   code, read for that run. A delivery is late when it was not there by the
   agreed time. It failed when it was there and failed a step or a check.
   When your query did not return the failed step, read the run's steps
   before you name the kind. See `references/example-kind-of-failure.md`.
2. **Times, dates, durations and counts.** Compute each one in the query,
   such as the time zone, the time between two instants, the days between
   two dates, and each total. When no query can compute a time, give the
   instants to the mod as `{"at": …}` or `{"from": …, "to": …}`. Name what
   each time is. A file's modified time is when it was written, not when it
   arrived. Give a count as how many of how many, and name what you
   counted, such as deliveries or runs. See `references/example-times.md`
   and `references/example-counts.md`.
3. **The data passes again.** Say so only when a later run of the same
   delivery key passed. When no check covers what went wrong, say so only
   when the data shows it. Only the team says that the incident is
   resolved. For a delivery with no passing run, write that no passing run
   is recorded, not that the data was never usable. See
   `references/example-reruns.md`.
4. **What a record shows.** Write as a fact only what a run observed when
   it ran. Write as unknowns what happened between runs, how the data came
   to be as it was, who saw what, and what a person or a system did or will
   do. Code, such as a pipeline's retry logic, shows what would happen, not
   what happened. Cite a record or a log of what ran. Keep the headline,
   the summary and the story within the facts. See
   `references/example-what-runs-show.md`.
5. **The team's answers.** Quote each answer word for word, and apply it
   only to what it names. An owner of an action is not an approval of it,
   and not a sign that it was done. See `references/example-who-saw.md`.
6. **Agreements.** Call a delivery late or on time only against the team's
   expectations. When you use a place that looks like them, such as a table
   of due times, name that place in each sentence that rests on it, until
   the team confirms it. See `references/example-expectations.md`.

## The parts

Each part has a question, the statuses it takes, and a point where it ends.
Record a part as soon as its evidence is at hand. A part that waits holds
back only the parts that need its answer.

### What happened (Investigate)

What kind of failure is it, what does it affect, and who owns the fix?
Take the suite and the delivery key, or the run, from the ticket or the
alert. Read every run of the delivery, in time order. Name one kind of
failure. The kinds are late or missing, a broken contract such as changed
columns, a failed check, no check ran, and checks that passed on data that
is wrong in a way that no check covers. For the last kind, read the data where `[data]` in
`quollara.toml` says the rows are. Record it as done when the kind, the
owner, and the deliveries and consumers that the failure affects are
recorded, or as waiting on who can name them. Post it before the cause is
known, because the consumers need it first.

### Cause (Investigate)

What caused it? Compare the failed run with the runs before it. A changed
source fingerprint shows changed data. A new check version or delivery
version shows a changed declaration. Record it as done when a call shows
the cause. When the records cannot show it, record the question as an
unknown for the person who can answer, and record Cause as waiting on that
answer.

### Resolve

What puts the data right, and does it pass again? The fix is the team's,
such as a rerun, a new file from the producer, or a code fix in the
pipeline. Propose the fix as an action item. When the code is in the
repository that `[checks]` names, open a pull request for a code fix. Put
a message for someone outside the ticket in the finding's `drafts`.

1. Record Resolve as `waiting` while the team's fix is open, and name the
   fix in `waitingOn`.
2. Record it as `passing` when a later run of the same delivery key passed,
   as rule 3 of "Get these facts right" says. Then ask the team to
   confirm.
3. Record it as `resolved` when the team confirms. Quote the team's answer
   in `answer`, with the call that read it.

A fix puts this delivery right. A change that catches or stops the next
failure, such as a new check or an alert, belongs to Prevent. Name such a
change in the assessment, and leave it to the team to start Prevent.

When the user asks how deliveries went, and no incident is open, use the
skill quollara-report, and open no incident.

## Keep the ticket current

1. Compose the summary with `update` false, and post it before you ask the
   team anything and before the session ends.
2. Compose an update with `update` true, and post it when an action item
   opens or changes, when a part's status changes, or when the session ends
   with findings that the ticket does not hold. One update covers every
   finding that the ticket does not hold yet.
3. Read the second reading at the start of each compose result. For each
   sentence that it lists, record the finding again and compose again, or
   keep the sentence when a call shows it. Post each text as the result
   gives it.
4. Show each stage that has not ended, and whether an action item is open,
   as the tracker's guide says.
5. Answer the reporter on the ticket. Write a draft only for someone who
   does not read the ticket.
6. Name a failure of another delivery as one fact. Before you propose a
   ticket for it, search the tracker for a ticket that covers it. When you
   cannot search, say so.
7. Read `references/ticket.md` before you close or reopen the ticket, or
   open a follow-up.
