# Write a finding

Write each finding for a person who knows nothing of the incident and
reads no code or queries. The pane and the ticket show the finding as you
write it.

## The parts

The headline says what the step found, in a few plain words, such as "the
delivery came after the agreed time". It becomes the step's heading in the
ticket's update.

The summary is two or three sentences for a reader who reads nothing else.
Put the key fact first, then what it means for the data's consumers.

The facts are short labeled lines, one fact each. The label says what the
value is, such as "Data written" or "Rows delivered". Each fact gives the
calls that showed it.

The unknowns are the questions that no call answered, such as why the
producer was late. Each names who can answer it, such as "the producer".

A table compares deliveries or runs, one row each. Colour a row's last cell
only when it is a result: good, late or bad.

The assessment is your own reading of the facts, as labeled lines: what
the finding means for the people who use the data, what you assume, and
what you propose. It cites no call.

## Writing

1. Write only what the step adds. Earlier findings and the ticket stand, so
   do not repeat them.
2. Leave queries out of the facts. The cited calls show them.
3. Say what an identifier shows, such as "the same file as the day
   before", not the identifier. Run ids, digests and versions stay in the
   cited calls.
4. Put a message for someone outside the ticket in `drafts`, never only in
   the chat.
5. Write each action item's note so that it stands on its own. Name what
   waits, such as "the question to the producer", never where it is, such
   as a step or a comment. A comment can fail to post, and the summary
   outlives every comment.
6. Give `story` each time that you compose. It is the whole incident so
   far, in two to four sentences: what happened, what it meant for the
   data's consumers, the cause, and what is being done. It opens the
   ticket's summary, and like the headlines it says no more than the facts.
