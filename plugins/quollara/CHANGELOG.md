# Changelog

The Claude Code plugin `quollara` is released apart from the Python
library, with its own version. This file records the plugin's changes; the
library's are in the repository's `CHANGELOG.md`.

## 0.1.0 — unreleased

### Added

- The plugin brings Claude into your team's data incident loop. Claude runs
  the loop on its own, handling incidents and analyzing and reporting on
  data quality from the run records. The incident pane and the ticket show
  each fact of a finding with the calls it rests on, MCP calls and record
  files read from a folder, or that no call showed it.
- The skill `quollara-setup` writes `quollara.toml` for the workspace.
  The skills `quollara-incident` and `quollara-report` handle an incident
  and report on the deliveries of a period. The skill
  `quollara-records-and-trackers` holds a guide for each system they reach.
