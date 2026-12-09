# Guideline for agents: the Claude Code plugin

This folder is where the Claude Code plugin `quollara` is developed. The
plugin itself is `quollara/`: its skills (`skills/`), its mod (`hooks/`,
`types/`) and the mod's tests (`tests/`). The files beside it, such as this
guideline and the tools' configuration, are for development only. The
repository's [AGENTS.md](../AGENTS.md) applies here too. This file adds what
is different for the plugin's TypeScript.

## What ships

A team's install copies the plugin's folder, `quollara/`, and nothing beside
it. Claude Code has no way to leave out a file of that folder, so keep only
what the plugin needs there. Put every development file in this folder
instead. The tests stay in the plugin's folder, because
`claude plugin test` runs only the tests inside it.

The team's agent may start with no context, and with its own setup and
data. Keep every file of the plugin's folder generic, so that nothing in it
can pass for a fact about the team's own incident:

1. No data from a real incident, a test run or a demo: no dataset, project,
   repository or file names, and no real dates or figures.
2. No product names outside a records or tracker guide, and a tracker's
   writer.
3. Write test data as made-up, neutral values, such as a daily file for 1
   January 2000 and the account `acme-prod`.

## Versioning

The plugin is released apart from the Python library. Its version lives
only in `quollara/.claude-plugin/plugin.json`, and follows the repository's
versioning rules: Semantic Versioning, one bump per release at the level of
the largest change, and before 1.0.0 a breaking change bumps the minor
version. The plugin's public API is what its README and skills promise: the
skills' names and what they do, `quollara.toml`, the incident pane's tools,
and the ticket convention.

Record each change users can see in the plugin's own `quollara/CHANGELOG.md`,
under the next version's `— unreleased` heading, in the same change. A
change to the plugin never goes in the library's `CHANGELOG.md`, and a
change to the library never goes in the plugin's. A release of the plugin
is tagged `plugin-v<version>`, apart from the library's `v<version>`.

## Tools and setup

The mod's code runs inside Claude Code, which loads the TypeScript as it is.
The plugin installs no package. Node and npm run only the checks, with the
tools pinned in `package.json` and `package-lock.json`. Do not edit the lock
file by hand.

1. Install the tools: `npm ci --prefix plugins`.
2. Lay Claude Code's types once: start `claude --plugin-dir plugins/quollara`,
   then quit it. Claude Code writes its declarations of the mod API to
   `quollara/.claude-plugin/types/`. They are Claude Code's, so the
   repository never holds them, and the type check stops with this step when
   they are missing.
3. Run every check: `npm --prefix plugins run check`.

CI runs the layout, the validation and the tests in the job `plugin` of
`.github/workflows/tests.yml`, on the Claude Code version that it pins. It
cannot lay the types, so it runs neither the type check nor ESLint: the
pre-commit hooks run them on each commit that changes the plugin's code.

## Code style

Follow the [Google TypeScript Style Guide](https://google.github.io/styleguide/tsguide.html).
Prettier owns the layout, with Google's settings: semicolons, single quotes
and 80 columns. ESLint checks the rest with type-aware rules, such as named
exports only, `import type` for types, and no `any`.

Keep a function small and focused, and give it a name that says what it does.
Keep comments on their own line above the code they explain.

`hooks/register.tsx` wires the hooks and alone reads and writes the mod's
state. Claude Code lists the values that a mod keeps from the atoms that each
file creates, and refuses to load a module that reads an atom created in
another file. The other modules work on values: `pane/` draws the pane from
what it is given, `tools/` apply each tool to the incident, and `trackers/`
write the ticket's text.

## Doc comments

Write TSDoc comments with the same parts as the Python docstrings: what the
function does, its side effects, its parameters, its result, and the errors
it throws. Write focused sentences that are easy to follow, in the style of
the user docs.

```ts
/**
 * Counts the pending update as posted when a call posted it. The ticket then
 * holds the update's headlines, findings and action items.
 *
 * @param incident - The incident open in this session, or null.
 * @param input - The input of an MCP call that the agent made.
 * @param status - How the call ended.
 * @returns The incident with the update on its ticket, or null when the call
 *   did not post the update.
 */
```

1. Start each module with a `@fileoverview` comment that says what the
   module holds and why.
2. Give every function at a module's top level a doc comment with
   `@param name - description` for each parameter, and `@returns` when it
   returns a value. Add `@throws` when it throws.
3. Write the types in the signature, never in the comment.
4. A function nested in another, or an arrow function in a value, needs only
   a one-line comment.
5. Tests need no doc comments. A test's name says what it checks.

## Text that the agent reads

The tools' descriptions, schemas, results and errors reach the agent. Write
them in the style of the skills: plain sentences, one instruction each, with
no "X: list" sentences. Keep them generic: no product, project or dataset
names, and no data from a test or a demo. A tracker's own words belong in its
writer (`hooks/trackers/`) and its guide (`skills/quollara-records-and-trackers/`).

## Tests

Test with Claude Code's test kit, `claude plugin test`. Follow the unit-test
rules of the repository's AGENTS.md, mapped to TypeScript:

1. `quollara/tests/` mirrors `quollara/hooks/`: one test file for each module
   that has tests, such as `tests/tools/compose-update.test.tsx`.
2. Group a file's tests in one `describe` for each subject, such as
   `describe('compose_update', ...)`.
3. Name each test by the behavior it checks, without the subject.
4. Put helpers that several test files use in `tests/support/`.

## Pre-commit hooks

The hooks run only when the plugin's code changes (`quollara/hooks/`,
`quollara/types/`, `quollara/tests/`, the manifest), or the development
files in this folder. They format with
Prettier, fix with ESLint, check the types, and run the tests. Validation
also runs when a skill or the marketplace changes. Install the tools (step 1
above) before you commit a change to the plugin.
