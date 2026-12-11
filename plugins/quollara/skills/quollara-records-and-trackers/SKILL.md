---
name: quollara-records-and-trackers
description: How to reach Quollara's run records where a team keeps them, how to act on an incident's ticket in the team's tracker, how to propose a change to the team's checks, and how to read a dataset's rows. One guide for each supported system. Read the guide you need when another Quollara skill sends you here.
---

# Records and trackers

Read the guide for each system that quollara-setup, quollara-incident,
quollara-prevent or quollara-report needs, and only those guides. Find it in
the tables below by the section of `quollara.toml` and the `kind` in it. A
guide says what to ask at setup, what to write in `quollara.toml`, which MCP
server reaches the system, and how to do each task with that server.

## Locations of the records

| Kind | Location | Guide |
| --- | --- | --- |
| `bigquery` | The record tables in a BigQuery dataset | `references/records-bigquery.md` |
| `local` | Record files in a folder | `references/records-local.md` |

## Trackers

| Kind | Tracker | Guide |
| --- | --- | --- |
| `github` | GitHub issues | `references/tracker-github.md` |

## Checks

| Kind | Where the team keeps its checks | Guide |
| --- | --- | --- |
| `github` | The suites' code in a GitHub repository | `references/checks-github.md` |

## Data

| Kind | Where a dataset's rows are | Guide |
| --- | --- | --- |
| `bigquery` | A BigQuery table | `references/data-bigquery.md` |

## A system without a guide

If no guide covers the team's system, work from the procedure of the skill
that sent you here. Find the connected MCP server that reaches the system,
list its tools, and use the tool that does each task. Tell the user that no
guide covers the system, and what you used.
