# Pull requests

A pull request makes one change to Quollara and shows that the change is
right. This page says how to scope it, title it, describe it and disclose
generative AI tooling. The template in `.github/pull_request_template.md`
holds the sections below.

## Scope

Make one change per pull request. A fix, a feature, a docs revision and a CI
change are separate pull requests, even when you find them together. Keep a
branch on your machine until it is ready, rebase it onto `main`, and open
the pull request when it is complete. Every pull request should end merged:
do not close one and open a replacement.

## Title

Write the title as a [Conventional Commits](https://www.conventionalcommits.org/)
summary: `type(scope): summary`.

- `type` is one of `feat`, `fix`, `docs`, `ci`, `refactor`, `test` or
  `chore`.
- `scope` is optional and names the part you changed, such as `delivery`,
  `folder`, `polars` or `site`.
- `summary` is in the imperative mood and lowercase, has about 60 characters
  at most, and has no period at the end.

For example, `fix(delivery): quote text values in delivery keys` or
`docs: restructure the user guide into five tabs`.

Pull requests merge by squash. The title becomes the subject of the one
commit that lands on `main`, and the branch's commit messages become its
body. Give commit subjects the same form as the title, and put the
explanation in the commit body. A pull request merges only when its checks
pass on a branch that is up to date with `main`. When `main` moves, rebase
the branch or use the pull request's Update branch button.

## Description

Fill in every section of the template.

- **Summary:** what changes and why, in one to three sentences.
- **Changes:** one line for each change a reviewer should know about.
- **Versioning:** the change's impact under
  [Semantic Versioning](../AGENTS.md#versioning) (none, patch, minor or
  major), and whether `CHANGELOG.md` records it. Say why when it does not.
- **Verification:** the commands you ran and their results. Name any live
  test you ran, and what it cost: BigQuery and Snowflake bill each query.
- **Checklist:** confirm each item, or say why it does not apply.
- **Generative AI:** see the next section.

## Generative AI-assisted contributions

You may use generative AI tooling to write code, tests or docs. You remain
the author of the pull request, and responsible for every line in it.

- Read and understand all of the change before you open the pull request.
- Verify it as you would your own work: run the tests, run the examples,
  and check each claim in the docs against the code.
- Do not give the tooling secrets, credentials or personal data, and do not
  let them into the change.
- Use only tooling whose terms let you contribute its output under the
  project's [Apache License 2.0](../LICENSE).
- Disclose the tooling in the pull request. Tick **Yes**, name the tool and
  the model, and keep the `Generated-by:` line, for example:

```markdown
- [X] Yes — Claude Code (Opus 5.5)

Generated-by: Claude Code (Opus 5.5) following [the guidelines](https://github.com/quollara/quollara/blob/main/contributing-docs/pull-requests.md#generative-ai-assisted-contributions)
```
