# Changelog

The Claude Code plugin `quollara` is released apart from the Python
library, with its own version. This file records the plugin's changes; the
library's are in the repository's `CHANGELOG.md`.

## 0.1.0 — unreleased

### Added

- The plugin brings Claude into your team's data incident loop. Claude runs
  the loop on its own, handling incidents and analyzing and reporting on
  data quality from the run records. The incident pane and the ticket show
  each step with the status that Claude gave it, done or waiting and on
  what. They keep apart each finding's facts, each with the calls it rests
  on, MCP calls and record files read from a folder; its questions that no
  call answered, with who can answer them; and Claude's own assessment.
- The skill `quollara-setup` writes `quollara.toml` for the workspace.
  The skills `quollara-incident` and `quollara-report` handle an incident
  and report on the deliveries of a period. The skill
  `quollara-records-and-trackers` holds a guide for each system they reach.
