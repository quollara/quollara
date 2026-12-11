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

## Rules

1. Write only what the step adds. Earlier findings and the ticket stand.
   Do not repeat them.
2. Give a moment as `{"at": "<ISO-8601 instant>"}`. The pane writes it in
   the tracker's time zone. Write any other time of day as the pane does,
   with AM or PM, such as 6:00 AM.
3. Leave queries out of the facts. The cited calls show them.
4. Say what an identifier shows, such as "the same file as the day
   before", not the identifier. Run ids, digests and versions stay in the
   cited calls.
5. Write what the records cannot show as an unknown, with who can answer
   it.
6. Put a message for someone else to send in `drafts`, never only in the
   chat.
7. Write each action item's note so that it stands on its own. Name what
   waits, such as "the question to the producer", never where it is, such
   as a step or a comment. A comment can fail to post, and the summary
   outlives every comment.
8. Claim only what you counted, over the same deliveries and period. A
   count of one month says nothing of the quarter. Give a count as how
   many of how many, and say what each one is: deliveries or runs.
9. Write each fact from what a call that you made showed, for the time
   that it showed it: the ticket's words, a record, the data, or a file.
   A run observes one moment. It shows nothing of the hours between runs,
   of what people saw, were told or will see, of what another system such
   as an alert or a dashboard shows, or of what a person or a change will
   do. Write each of these as an unknown. A summary or a headline says
   nothing that no fact shows, and it marks your assessment as yours.
10. Give a team decision the scope that the team gave it. If it could
    reach other deliveries or later ones, ask, and never widen it yourself.
11. Give `story` each time that you compose an update. It is the whole
    incident so far, as a short story of two to four sentences: what
    happened, what it meant for the data's consumers, the cause, and what is
    being done. It opens the ticket's summary.
