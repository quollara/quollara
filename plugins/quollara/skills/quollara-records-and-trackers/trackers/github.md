# Incidents in GitHub issues

An incident is a GitHub issue with the label `incident`. The top of its
body holds the incident's summary, so that every reader sees it first. Its
comments hold the updates, and its labels show the steps that are not done
and whether an action item is open.

## Setup

Ask the user for these facts, and write them in `[tracker]`:

| Key | What it is | Example |
| --- | --- | --- |
| `kind` | Always `github`. | `github` |
| `repository` | The repository that holds the incident issues, as owner/name. | `my-org/data-incidents` |
| `time_zone` | The IANA time zone that the team reads the issues in. GitHub shows times in each reader's own zone, so ask which zone the team uses. | `UTC` |

The default labels are below. If the team uses other names, write them in
`[tracker.labels]` with the keys `incident`, `step` and `waiting`:

```toml
[tracker.labels]
incident = "incident"
step = "step: {step}"
waiting = "open action item"
```

`{step}` stands for the step's name: detect, triage, diagnose, resolve,
prevent or report. The labels must exist in the repository. Ask the user to
create the labels that do not exist: the `issues` toolset of GitHub's MCP
server cannot create labels.

## The MCP server

Use GitHub's MCP server with its `issues` toolset. It reads issues and
comments, adds and edits comments, edits an issue's body, and changes an
issue's labels and state. It signs in as a GitHub user, who needs write
access to issues in the repository.

The permission settings allow the tools that the tasks below use. The tool
that edits an issue also closes and reopens it, so a permission rule
cannot keep closing apart from editing. Closing stays with the team as
quollara-incident says.

## Tasks

| Task | How |
| --- | --- |
| Read the ticket | Read the issue, then its comments. The summary is the top of the issue's body, from `## Incident summary` to the hidden line `<!-- end of the incident summary -->`. |
| Find a ticket | Search the repository's issues, open and closed, with `search_issues`, by the delivery's date or name, such as `repo:<owner>/<name> is:issue <delivery date>`. Read each issue that matches before you say that it covers the delivery. |
| Post an update | Add a comment to the issue. |
| Keep the summary current | Edit the issue's body. Replace the summary, up to and with its hidden last line, and keep the rest of the body as it is. If the body has no summary, put the summary at the top, then a line `---`, the heading `### Original report`, and the body's text as it was. |
| Show the steps | Set the label `step: <step>` for each step that is not done, and remove the `step:` label of each step that is done. When every step is done, no `step:` label stays. Keep the label `incident`. |
| Show that an action item is open | Add the label `open action item` while an action item is open. Remove it when none is open. |
| Open a follow-up | Create an issue that links the incident's issue in its first line, such as "Follow-up to #<number>". |
| Close the incident | Close the issue with the reason "completed". Use "not planned" when the team decides not to act. |

Setting the labels keeps the issue current. Closing or reopening an issue
changes its state: do it only as the ticket convention of quollara-incident
says.
