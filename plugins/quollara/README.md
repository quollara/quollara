# Quollara for Claude Code

This plugin brings Claude into your team's data incident loop. Quollara
checks each data delivery and records what it found, which gives your team
the evidence for every step of the loop. With this plugin, Claude runs the
loop on its own and reliably, handling incidents and analyzing and
reporting on data quality from that evidence, and keeps each incident's
ticket current. Your team reviews its work as needed to close the loop.
Claude asks a person only for what the team keeps for itself, such as
telling the producer or changing a check.

The incident pane beside the chat shows the incident's steps, what each
step found, and the calls that each fact rests on.

## What it holds

The skill `quollara-setup` asks where the team keeps its run records and
which tracker holds its incidents, writes `quollara.toml` in the workspace,
and checks that Claude can read the records. It also proposes the
workspace's permission settings, which keep the team's actions, such as
merging a pull request, out of Claude's reach. The skill `quollara-incident`
handles an incident through the six steps of the data incident loop. The
skill `quollara-report` reports how the team's deliveries went over a
period, from the records and the team's own expectations. The skill
`quollara-records-and-trackers` holds one guide for each system that the
other skills reach: the records, the tracker, the team's checks and the
data.

The incident pane opens with `/incident`. Its four tools open the
incident, record a step's finding, update the action items, and compose the
ticket's text. Before Claude posts, a second reading with none of the
session's history checks the text against the calls that it cites. Claude
posts the text with the tracker's own MCP server, so each write shows in the
session and follows its permissions.

## Install

1. Add this repository's marketplace, and install the plugin:

    ```text
    /plugin marketplace add quollara/quollara
    /plugin install quollara@quollara
    ```

   Claude Code adds the marketplace to your user settings, and installs the
   plugin for you in every project. To install it for one project only,
   and share it with the team through the project's `.claude/settings.json`,
   run `claude plugin install quollara@quollara --scope project` in the
   project's folder.

   Claude Code can say that the option `hide` is not set. You can leave it
   unset. It lists text that the incident pane hides, such as an account
   or a server name: set it with `/plugin configure quollara@quollara`
   when you need it.

2. Connect an MCP server that reads the run records, such as Google's
   BigQuery MCP server, and the MCP server of your tracker, such as
   GitHub's.
3. Ask Claude to set up Quollara. It asks a few questions and writes
   `quollara.toml`.

Then give Claude an incident's ticket or alert: "Check this incident
ticket: <link>".
