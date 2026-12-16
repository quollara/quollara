# Checks in a GitHub repository

A team declares its suites in code, in a GitHub repository. When an incident
shows that a check is missing or wrong, the agent proposes the change as a
pull request there, with the skill quollara-prevent. The team reviews it,
and the merge is the team's decision.

## Setup

Ask the user for these facts, and write them in `[checks]`.

| Key | What it is | Example |
| --- | --- | --- |
| `kind` | Always `github`. | `github` |
| `repository` | The repository that holds the suites, as owner/name. | `my-org/data-pipelines` |
| `path` | The file or folder that declares the suites. | `pipelines/checks` |
| `branch` | The branch that the team merges changes into. | `main` |

## The MCP server

Use GitHub's MCP server with its `repos` and `pull_requests` toolsets. It
reads files, creates a branch, writes files on it, and opens a pull
request. It signs in as a GitHub user, who needs write access to the
repository to create a branch.

The permission settings allow the tools that the tasks below use, and
deny `merge_pull_request` and each tool that deletes a branch or a file.
The tool that writes a file can write to any branch, so a permission rule
cannot keep it off the team's branch. Protect `branch` in GitHub, so that
only a reviewed pull request changes it.

## Tasks

| Task | How |
| --- | --- |
| Read the checks | Read the files under `path` on `branch`. Find the incident's suite by its name, and how the team declares its checks. |
| Propose a change | Create a branch from `branch`, named `incident-<ticket>-<a few words>`, such as `incident-42-dropoff-after-pickup`. Write the change on it. Open a pull request into `branch`. Its title says the change. Its body says what went wrong, what the check does and how often it would have fired, and it links each ticket. |
| See whether the change is made | Read the pull request. Merged means that the team made the change in the repository, not that the check runs. Say that it runs only when a run in the records shows the new check version. Closed without a merge means the team decided against it. |
