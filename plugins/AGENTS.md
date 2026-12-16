# Guideline for agents: the Claude Code plugin

This folder is where the Claude Code plugin `quollara` is developed. The
plugin itself is `quollara/`: its manifest (`.claude-plugin/`) and its
skills (`skills/`). The plugin holds skills only. The repository's
[AGENTS.md](../AGENTS.md) applies here too. This file adds what is
different for the plugin.

## What ships

A team's install copies the plugin's folder, `quollara/`, and nothing beside
it. Claude Code has no way to leave out a file of that folder, so keep only
what the plugin needs there. Put every development file in this folder
instead.

The team's agent may start with no context, and with its own setup and
data. Keep every file of the plugin's folder generic, so that nothing in it
can pass for a fact about the team's own incident:

1. No data from a real incident, a test run or a demo: no dataset, project,
   repository or file names, and no real dates or figures.
2. No product names outside a records or tracker guide.
3. Write examples with made-up, neutral values, such as a daily file for 1
   January 2000 and the account `acme-prod`.

## Versioning

The plugin is released apart from the Python library. Its version lives
only in `quollara/.claude-plugin/plugin.json`, and follows the repository's
versioning rules: Semantic Versioning, one bump per release at the level of
the largest change, and before 1.0.0 a breaking change bumps the minor
version. The plugin's public API is what its README and skills promise: the
skills' names and what they do, `quollara.toml` and the ticket
convention.

Record each change users can see in the plugin's own `quollara/CHANGELOG.md`,
under the next version's `— unreleased` heading, in the same change. A
change to the plugin never goes in the library's `CHANGELOG.md`, and a
change to the library never goes in the plugin's. A release of the plugin
is tagged `plugin-v<version>`, apart from the library's `v<version>`.

## Checks

Claude Code validates the plugin and the marketplace:
`claude plugin validate plugins/quollara && claude plugin validate .`. The
pre-commit hook `plugin-validate` runs it when a skill, the manifest or the
marketplace changes, with the `claude` command on the machine that
commits. CI runs it in the job `plugin` of `.github/workflows/tests.yml`,
on the Claude Code version that it pins.

Write the skills in the style of the user docs: plain sentences, one
instruction each, with no "X: list" sentences.
