# Changelog

The Claude Code plugin `quollara` is released apart from the Python
library, with its own version. This file records the plugin's changes; the
library's are in the repository's `CHANGELOG.md`.

## 0.1.0 — unreleased

### Added

- The plugin brings Claude into your team's data incident loop. Claude
  handles incidents and reports on data quality from the run records.
  Claude tracks each incident in three stages. Investigate finds what
  happened and then the cause. Resolve follows the team's fix until the
  data passes again and the team confirms it. Prevent proposes the change
  that the team agrees or declines. The ticket's summary shows each stage
  with its status, and a status that rests on the team, such as resolved,
  needs the team's answer quoted word for word. The ticket's updates keep
  apart each finding's facts, each with the calls it rests on; its
  questions that no call answered, with who can answer them; and Claude's
  own assessment.
- The skill `quollara-setup` writes `quollara.toml` and the workspace's
  permission settings, which keep the team's actions, such as merging a
  pull request, out of Claude's reach.
  The skills `quollara-incident`, `quollara-prevent` and `quollara-report`
  handle an incident, prevent a failure from one ticket or several, and
  report on the deliveries of a period. The skill
  `quollara-records-and-trackers` holds a guide for each system they reach.
