# Incidents in GitHub issues

An incident is a GitHub issue with the label `incident`. The top of its
body holds the incident's summary, so that every reader sees it first. Its
comments hold the updates, and its labels show the stages that have not
ended and whether an action item is open.

## Setup

Ask the user for these facts, and write them in `[tracker]`.

| Key | What it is | Example |
| --- | --- | --- |
| `kind` | Always `github`. | `github` |
| `repository` | The repository that holds the incident issues, as owner/name. | `my-org/data-incidents` |
| `time_zone` | The IANA time zone that the team reads the issues in. GitHub shows times in each reader's own zone, so ask which zone the team uses. | `UTC` |

The default labels are below. If the team uses other names, write them in
`[tracker.labels]` with the keys `incident`, `stage` and `waiting`.

```toml
[tracker.labels]
incident = "incident"
stage = "stage: {stage}"
waiting = "open action item"
```

`{stage}` stands for the stage's name, which is investigate, resolve or
prevent. The labels must exist in the repository. Ask the user to create
the labels that do not exist, because the `issues` toolset of GitHub's MCP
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
| Write the texts | Write GitHub-flavoured Markdown. Give the summary's title as `## Incident summary`, end the summary with the hidden line `<!-- end of the incident summary -->`, and put its other headings at `###`. Give an update's heading at `##` and its parts at `###`. Write facts as a list with each label in bold, such as `- **Rows delivered:** 1,852 (calls 2, 3)`. Write an action item as a list item in bold, with its state and note in a quote under it. Put a table's title in bold above it. Fold the evidence in `<details><summary>Evidence</summary>`, with each query in a code block. Write the time-zone line as `<sub>Times are in <zone>.</sub>`. |
| Read the ticket | Read the issue, then its comments. The summary is the top of the issue's body, from `## Incident summary` to the hidden line `<!-- end of the incident summary -->`. |
| Find a ticket | Search the repository's issues, open and closed, with `search_issues`, by the delivery's date or name, such as `repo:<owner>/<name> is:issue <delivery date>`. Read each issue that matches before you say that it covers the delivery. |
| Post an update | Add a comment to the issue. |
| Keep the summary current | Edit the issue's body. Replace the summary, up to and with its hidden last line, and keep the rest of the body as it is. If the body has no summary, put the summary at the top, then a line `---`, the heading `### Original report`, and the body's text as it was. |
| Show the stages | Set the label `stage: investigate` until What happened and Cause are done, and `stage: resolve` until Resolve is resolved. Set `stage: prevent` while Prevent is proposed. Remove each `stage:` label once its stage ends. Keep the label `incident`. |
| Show that an action item is open | Add the label `open action item` while an action item is open. Remove it when none is open. |
| Open a follow-up | Create an issue that links the incident's issue in its first line, such as "Follow-up to #<number>". |
| Close the incident | Close the issue with the reason "completed". Use "not planned" when the team decides not to act. |

Close or reopen an issue only as the skill quollara-incident says.
