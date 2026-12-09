# Post after several steps

## The situation

In one session, the agent finishes several steps of the loop, and records
a finding for each.

## Done well

After each step, the agent keeps the ticket's summary current. It composes
one update when the team needs to know, such as when an action item opens
or the session ends. The update covers every step that the ticket does not
hold yet: the newest step's news first, then each step in order under its
headline, with its facts and evidence.

## Done badly

The agent posts a comment after every step, and the team gets a
notification for each. Or it composes and posts only the last step, and the
facts and evidence of the earlier steps stay in the incident pane, where
the next reader of the ticket cannot see them.

## The rule

Keep the summary current after each step, and post an update only when the
team needs to know. One update covers every finding that is not on the
ticket yet. See "Keep the ticket current" in `SKILL.md`.
