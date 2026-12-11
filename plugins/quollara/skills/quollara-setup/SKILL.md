---
name: quollara-setup
description: Sets up Quollara in a workspace. Asks the user where the run records are and which tracker holds the team's incidents, writes quollara.toml and the workspace's permission settings, and checks that the agent can read the records. Use it when quollara.toml is missing, when the user asks to set up or connect Quollara, or when an incident cannot start because the records are not found.
---

# Set up Quollara

Quollara saves a run record for each run of a suite. To work an incident,
an agent must find these records and the incident's ticket. This skill asks
the user for these facts and writes them in `quollara.toml`, at the top of
the workspace. The team keeps the file in its repository, so every person
and every agent on the team reads the same facts, and a change to them is
reviewed.

The file holds no secrets. Each location of the records and each tracker
signs in its own way, through its MCP server. Never ask the user for a
password, a token or a key, and never write one in the file.

## Procedure

1. Look for `quollara.toml` at the top of the workspace. If it exists, read
   it and go to step 7.
2. Ask the user where the team keeps the run records. Give as choices the
   locations that the skill quollara-records-and-trackers has a guide for,
   and "somewhere else".
3. Read the guide for that location in quollara-records-and-trackers. Ask
   only the questions that the guide lists. If the user chooses "somewhere
   else", ask what the location is and how an agent can read it.
   Write in each section of the file only the keys that its guide lists.
   If you cannot read a guide, say so, and draft its section only once you
   can.
4. Ask which tracker holds the team's incidents, and which time zone the
   tracker shows times in. Read the guide for that tracker in
   quollara-records-and-trackers, and ask the questions that it lists. Ask
   for the names of labels or states only if the team does not use the
   guide's default names.
5. Ask whether the team keeps its checks in a repository where the agent
   may propose changes, and where the agent may read the rows of the
   datasets that the suites check. Both are optional: without them, the
   agent writes a proposed check as an action item, and cannot look at
   data that no check covers. For each, read the guide in
   quollara-records-and-trackers, and ask the questions that it lists.
6. Ask how much the agent does on its own: the level, in the table below.
   Check each section of the file against its guide. Then show the user
   the file, and write it when the user agrees.
7. Propose the workspace's permission settings, in `.claude/settings.json`
   at the top of the workspace. Each guide says which tools of its MCP
   server to allow and which to deny: allow the tools that the agent's
   tasks use, deny the tools that act for the team, and leave every other
   tool to ask. Name each tool as `mcp__<server>__<tool>`, with the
   server's name in the workspace. Where a guide says that a rule cannot
   keep the team's part apart, tell the user, and name the protection that
   the guide suggests. Show the user the rules, and write them when the
   user agrees, keeping the file's other settings.
8. Check the setup. Find the connected MCP server that reaches the records,
   as the location's guide says, and list the record tables or files. Then
   find the connected MCP server that reaches the tracker, and read one
   ticket. If the file names checks or data, read the checks' files, and
   the schema of each data table. If a server is not connected, tell the
   user which server the guide names and how to connect it, and stop.
9. Tell the user what you read: where the records are, the number of
   record tables or files, the start time of the newest run, the tracker
   that you can read, and the checks and data that you can read. Count
   only the record tables that the location's guide names, and name each
   other table beside them apart. Say nothing that you did not read, such
   as when the records were last loaded.

## The file

```toml
[records]
kind = "<location>"
# The keys that the location's guide lists.

[tracker]
kind = "<tracker>"
time_zone = "UTC"
# The keys that the tracker's guide lists.

[checks]
kind = "<place>"
# The keys that the checks guide lists.

[data.<dataset>]
kind = "<place>"
# The keys that the data guide lists.

[agent]
level = 3
```

`[records]` says where the run records are. `kind` names the location's
guide in quollara-records-and-trackers, and the other keys are the ones
that the guide lists.

`[tracker]` says where the team's incidents are. `kind` names the
tracker's guide, and `time_zone` is the IANA name of the zone that the
tracker shows times in. The other keys are the ones that the guide lists.

`[tracker.labels]` is optional. It holds the team's own names for the
labels or states that the tracker's guide uses, where they differ from the
guide's default names.

`[checks]` is optional. It says where the team declares its suites, so
that the agent can propose a change to a check as a pull request. `kind`
names the guide in quollara-records-and-trackers.

`[data.<dataset>]` is optional, one for each dataset whose rows the agent
may read. `<dataset>` is the dataset's name in the records. `kind` names
the guide.

`[agent]` sets the level of autonomy. The posting rules of
quollara-incident follow from it.

| Level | What the agent does |
| --- | --- |
| 1 | It answers questions about the records. It changes nothing. |
| 2 | It writes the findings, the ticket's updates and the changes that it proposes. A person posts them. |
| 3 | It posts its findings and updates on the ticket, and keeps its labels current. It proposes a change to a check as a pull request, and leaves the merge to the team. It asks a person before it closes or reopens the ticket, and before a message leaves the ticket, such as a question to the producer. This is the default. |
| 4 | It runs unattended, for example when an alert starts it. It posts its findings and updates, keeps the ticket's labels current, and proposes changes to checks as pull requests. It leaves closing the ticket and every decision to the team. |
