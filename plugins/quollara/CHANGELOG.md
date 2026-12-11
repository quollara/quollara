# Changelog

The Claude Code plugin `quollara` is released apart from the Python
library, with its own version. This file records the plugin's changes; the
library's are in the repository's `CHANGELOG.md`.

## 0.1.0 — unreleased

### Added

- The plugin brings Claude into your team's data incident loop. Claude runs
  the loop on its own, handling incidents and analyzing and reporting on
  data quality from the run records. Claude tracks each incident in three
  stages. Investigate finds what happened and then the cause. Resolve
  follows the team's fix until the data passes again and the team confirms
  it. Prevent proposes the change that the team agrees or declines. The incident pane and the ticket show each
  stage with its status, and a status that rests on the team, such as
  resolved, needs the team's answer quoted from the call that read it.
  They keep apart each finding's facts, each with the calls it rests
  on, MCP calls and record files read from a folder; its questions that no
  call answered, with who can answer them; and Claude's own assessment.
  Before Claude posts, a second reading with none of the session's history
  checks the ticket's texts against the calls they cite, and lists each
  sentence that those calls do not show. Claude gives What happened, Cause
  and Resolve a status before it ends its turn. Times between two instants are computed, not
  written by hand.
- The skill `quollara-setup` writes `quollara.toml` and the workspace's
  permission settings, which keep the team's actions, such as merging a
  pull request, out of Claude's reach.
  The skills `quollara-incident`, `quollara-prevent` and `quollara-report`
  handle an incident, prevent a failure from one ticket or several, and
  report on the deliveries of a period. The skill
  `quollara-records-and-trackers` holds a guide for each system they reach.
