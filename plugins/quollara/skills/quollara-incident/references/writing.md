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
value is, such as "Data written" or "Rows delivered".

A table compares deliveries or runs, one row each. Colour a row's last cell
only when it is a result: good, late or bad.

"What this means" says what the finding means for the people who use the
data. "Next" says which step comes next and what it does.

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
5. Say what the records cannot show, and who can answer it.
6. Put a message for someone else to send in `drafts`, never only in the
   chat.
7. Write each action item's note so that it stands on its own. Name what
   waits, such as "the question to the producer", never where it is, such
   as a step or a comment. A comment can fail to post, and the summary
   outlives every comment.
8. Claim only what you counted, over the same deliveries and period. A
   count of one month says nothing of the quarter. Give a count as how
   many of how many, and say what each one is: deliveries or runs.
9. Say who saw what, from where it was said. The reporter's own words in
   the ticket tell what the reporter saw. Never say what other people saw,
   were told or will see, or where an alert goes, unless the ticket or a
   record says so. Write it as a question for the team instead.
10. Say what another system shows only from that system. A passing run
    does not show that an alert cleared, that a dashboard shows the data,
    or that consumers used it. Each observation is of its own time: a check
    that found no file at five times says nothing of the hours between
    them, or after the last one.
11. Give a team decision the scope that the team gave it. If it could
    reach other deliveries or later ones, ask, and never widen it yourself.
    An answer that names who handles an action item does not decide the
    item, and promises nothing of its result.
12. Give `story` each time that you compose an update. It is the whole
    incident so far, as a short story of two to four sentences: what
    happened, what it meant for the data's consumers, the cause, and what is
    being done. It opens the ticket's summary.
