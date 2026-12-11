---
name: quollara-report
description: Reports how a team's data deliveries went over a period, from Quollara's run records and the team's own expectations. Answers the questions of operations, data owners, engineers, management and audit, such as whether the producer kept its contract, whether the data was usable on time, what keeps failing, and what exactly ran for one delivery. Use it when the user asks how deliveries or data quality went, for all datasets, one suite or one dataset, and for the Report step of an incident.
---

# Report how deliveries went

Answer how deliveries went by joining Quollara's run records with the
team's expectations. The records say what each run observed. The
expectations say when a delivery is due and when its data must be usable.
The team keeps them in its own place, such as a table in the warehouse, a
page in a wiki, or a document. Without the expectations, report what
failed, and call no delivery late or on time.

## Before you report

1. Read `quollara.toml` at the top of the workspace. If it is missing, use
   the skill quollara-setup first.
2. Read `references/records.md` of the skill quollara-incident before
   your first query.
3. Find the connected MCP server that reaches the records, as the
   location's guide in quollara-records-and-trackers says.

## Procedure

1. Find the question. Find who will read the report, the period, and the
   scope: every dataset, one suite, or one dataset. `references/questions.md`
   lists the questions that each reader asks. If the question is not clear,
   ask. If nobody will answer, take the period that the request names, or
   else the last full month, and say which you took.
2. Find the team's expectations, when the question needs them: when each
   delivery is due, and when its data must be usable. Ask the person where
   the team keeps them, such as a table, a page or a document. If you find
   a likely place yourself, such as a table beside the records that
   describes due times, you can report from it: say which place you used,
   and ask the person to confirm it. Until the person confirms it, name the
   place in each sentence that rests on it, the answer too. Read the
   expectations with the connected MCP server that reaches their place.
3. If the team keeps no expectations, or nobody will answer, report
   without them. Say that the report cannot tell on time from late, and
   what the team would need to keep. Call no delivery late or on time,
   and name no usual time as a deadline. Never take an expected time from a
   ticket, a chat or a guess: a report that the team repeats must give the
   same answer.
4. Answer from the records, as `references/questions.md` says for the
   question. When the expectations list each delivery that was due, count
   from that list: a delivery that no run checked is still due, and
   missed.
5. Write the report, as below.

## Write the report

Write for the reader that you found in step 1, who does not read SQL.

1. Start with the answer, in one or two sentences, with the period and the
   scope.
2. Give the evidence as a table: one row for each month, week, day or
   delivery, as the question needs. Name each column in plain words.
3. Under the table, say how to read it: what each count means, and what
   the reader can do with it.
4. Say what the report does not show, and why, such as a missing
   expectation, or a cause that only the producer knows.
5. Give each fact once. Give times in the time zone of `[tracker]
   time_zone`, or UTC, and say which.
6. Name each outcome by what the records show. For a delivery that no run
   passed, write that no passing run is recorded, not that the data was
   never usable. Compute each count in the query.
7. Before you answer, check each number of the text against the table: the
   counts in the answer and the notes must add up to the table's.

Answer in the chat. Write the report in a file or a document only when the
person asks for one, where the person says.

## In an incident

When the Report step of quollara-incident uses this skill, report the
incident's period. Find the expectations in the same way. Put the period's table in
the finding, and the incident's own days in the table's notes.

## What you may change

Change nothing. A report only reads, at every level.
