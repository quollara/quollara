---
name: quollara-report
description: Reports how a team's data deliveries went over a period, from Quollara's run records and the team's own expectations. Answers the questions of operations, data owners, engineers, management and audit, such as whether the producer kept its contract, whether the data was usable on time, what keeps failing, and what exactly ran for one delivery. Use it when the user asks how deliveries or data quality went, for all datasets, one suite or one dataset, and for the Report step of an incident.
---

# Report how deliveries went

Quollara's run records say what happened in each run. They never say what
the team expected, such as when a delivery is due, or when its data must be
usable. Each team decides that from its own agreements, and keeps it in its
own place: a table in the warehouse, a page in a wiki, or a document. A
report joins the two. Without the team's expectations, a report can say
what failed, but it cannot say what was late.

## Before you report

1. Read `quollara.toml` at the top of the workspace. If it is missing, use
   the skill quollara-setup first.
2. Read `references/records.md` of the skill quollara-incident. It says
   what the records mean.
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
   place in each sentence that rests on it, the answer too. Read the expectations with the
   connected MCP server that reaches their place.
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
6. Before you answer, check each number of the text against the table: the
   counts in the answer and the notes must add up to the table's.

Answer in the chat. Write the report in a file or a document only when the
person asks for one, where the person says.

## In an incident

The Report step of quollara-incident uses this skill for the incident's
period. Find the expectations in the same way. Put the period's table in
the finding, and the incident's own days in the table's notes.

## Ask, or act

A report reads and changes nothing, at every level.
