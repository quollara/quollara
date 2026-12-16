# Write a finding

Write each finding for a person who knows nothing of the incident and does
not read code or queries. The ticket shows the finding as you write it.

A call is a query or a read that you made with a tool, such as a query on
the records, a read of a record file, or a read of a ticket's comments.
Number the calls that an update cites, and show them in its evidence, as
`references/ticket.md` says, so that a reader can check each fact.

## What a finding holds

1. Write the headline as what the part found, in a few plain words, such
   as "the delivery came after the agreed time". It becomes the part's
   heading in the ticket's update.
2. Write the summary in two or three sentences for a reader who reads
   nothing else. Put the key fact first, then what it means for the data's
   consumers.
3. Write each fact as a short labeled line with the calls that showed it,
   one fact to a line. The label says what the value is, such as "Data
   written" or "Rows delivered".
4. Write each question that no call answered as an unknown, such as why
   the producer was late, and name who can answer it, such as "the
   producer".
5. Use a table to compare deliveries or runs, with one row each. Name the
   call that the table comes from.
6. Write the assessment as labeled lines of your own reading, such as what
   the finding means for the data's consumers, what you assume, and what
   you propose. The assessment cites no call.

## How to write it

1. Write only what the part adds. Earlier findings and the ticket still
   stand, so do not repeat them.
2. Leave queries out of the facts, because the cited calls show them.
3. Say what an identifier shows, such as "the same file as the day
   before", not the identifier itself. Run ids, digests and versions stay
   in the cited calls.
4. Write each message for someone outside the ticket as a draft in the
   update, never only in the chat. A draft states only what the finding's
   facts state, and asks about the unknowns.
5. Write each action item's note so that it stands on its own. Name what
   waits, such as "the question to the producer", not where it is, such as
   a part or a comment. A comment can fail to post, and the summary
   outlives every comment.
6. Tell the whole incident so far in the summary's story, each time that
   you update the summary. Write two to four sentences, with what
   happened, what it meant for the data's consumers, the cause, and what
   is being done to resolve and prevent it. Like the headlines, the story
   says no more than the facts.
