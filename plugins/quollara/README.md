# Quollara for Claude Code

This plugin brings Claude into your team's data incident loop. Quollara
checks each data delivery and records what it found, which gives your team
the evidence for every step of the loop. With this plugin, Claude handles
incidents and reports on data quality from that evidence, and keeps each
incident's ticket current. Your team reviews its work to close the loop.
Claude asks a person only for what the team keeps for itself, such as
telling the producer or changing a check.

Claude tracks each incident in three stages. Investigate covers the loop's
detect, triage and diagnose, and finds what happened and then the cause. Resolve follows
the team's fix until the data passes again and the team confirms it.
Prevent is the change that catches or stops the next occurrence, which the
team decides, often once a problem comes back. The ticket's summary shows
each stage's status, and its updates show what each part found and the
calls that each fact rests on.

## What it holds

The skill `quollara-setup` asks where the team keeps its run records and
which tracker holds its incidents, writes `quollara.toml` in the workspace,
and checks that Claude can read the records. It also proposes the
workspace's permission settings, which keep the team's actions, such as
merging a pull request, out of Claude's reach. The skill `quollara-incident`
investigates an incident and follows it until the team confirms it
resolved. The skill `quollara-prevent` proposes the change that prevents a
failure, from one ticket or several, and records the team's decision. The
skill `quollara-report` reports how the team's deliveries went over a
period, from the records and the team's own expectations. The skill
`quollara-records-and-trackers` holds one guide for each system that the
other skills reach, such as the records, the tracker, the team's checks and
the data.

The plugin holds skills only. Claude reads and writes each system with
that system's own MCP server, so each write shows in the session and
follows its permissions. A status that rests on the team, such as
resolved, needs the team's answer, quoted word for word.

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

2. Connect an MCP server that reads the run records, such as Google's
   BigQuery MCP server, and the MCP server of your tracker, such as
   GitHub's.
3. Ask Claude to set up Quollara. It asks a few questions and writes
   `quollara.toml`.

Then give Claude an incident's ticket or alert: "Check this incident
ticket: <link>".
