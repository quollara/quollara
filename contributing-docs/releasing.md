# Releasing

A release publishes one version of the Quollara library to PyPI. This page
says how to prepare a release, cut it, approve its upload and handle a broken
release, and what the repository needs once before the first release. The
versioning rules themselves are in [AGENTS.md](../AGENTS.md#versioning): what
counts as a patch, minor or major change, and how the changelog records each
change under the next version's `— unreleased` heading.

A release is a pull request, then a tag. The pull request dates the
changelog and records the checks that continuous integration does not run.
The tag, pushed on the merge commit, starts `.github/workflows/release.yml`,
which builds the package once, checks it, and publishes the same files to
TestPyPI and then, after a maintainer approves, to PyPI. Nothing is ever
published from a working copy.

## One-time setup

The workflow publishes by trusted publishing: PyPI accepts an upload from
this repository's release workflow without a stored token. Some of the
settings below need the repository to be public, since GitHub's free plan
offers environment reviewers and rulesets only to public repositories.

1. On [PyPI](https://pypi.org/manage/account/publishing/), add a pending
   trusted publisher for the project `quollara`, with the owner `quollara`,
   the repository `quollara`, the workflow `release.yml` and the
   environment `pypi`.
2. On [TestPyPI](https://test.pypi.org/manage/account/publishing/), with its
   own account, add the same publisher with the environment `testpypi`.
3. In the repository's settings, under Environments, create `testpypi`, and
   create `pypi` with the maintainers as required reviewers. Leave "Prevent
   self-review" off, so that a maintainer who pushed the tag can approve
   their own release. Limit both environments' deployments to tags that
   match `v*`.
4. Under Rules, add a tag ruleset that targets `v*` and `plugin-v*`. It
   restricts creations, updates and deletions and blocks force pushes, with
   the repository's administrators allowed to bypass it. A tag that has
   been released then cannot be moved or deleted.

## Prepare the release

Choose the version from the changelog: the largest change under the
`— unreleased` heading sets the level, as AGENTS.md says. Before 1.0.0, a
breaking change bumps the minor version and any other change the patch
version.

Run the checks that continuous integration does not run, on `main` as it
will be released. These are the whole suite and the live tests with
coverage, and the thorough generated-data profile.

```sh
uv run --locked coverage run -m pytest
uv run --locked coverage run -a -m pytest --live -m live
uv run --locked coverage report
uv run --locked pytest --hypothesis-profile=thorough
```

The live tests need the services and settings that
[CONTRIBUTING.md](../CONTRIBUTING.md) lists. BigQuery and Snowflake bill
each query, so note what they cost.

Then open the release pull request from a branch named `release/<version>`,
titled `chore(release): <version>`, such as `chore(release): 0.2.0`. It
changes two things. It sets the version with `uv version <version>`, which
also updates `uv.lock`, unless `pyproject.toml` already has it. It replaces
`— unreleased` in the version's changelog heading with the day you will tag
it, such as `## 0.2.0 — 2027-01-15`. Its Verification section lists the
checks above with their results and what the live tests cost. Merge it as
any other pull request.

## Cut the release

Tag the merge commit on `main` with an annotated tag, and push that one tag.

```sh
git switch main
git pull --ff-only
git tag -a v0.2.0 -m "Quollara 0.2.0"
git push origin v0.2.0
```

Push the tag by its name, never with `--tags`, which would push every local
tag. The tag starts the release workflow, which runs its jobs in order and
stops at the first that fails.

1. `build` checks that the tag is on `main`, that it names the version in
   `pyproject.toml`, and that the changelog has that version's heading with
   a date. It takes that heading's section as the release's notes. It
   points the README's paths at the tag, since PyPI shows the README with
   no repository to find relative paths in, and builds the wheel and the
   source distribution once. `twine check --strict` then checks that PyPI
   can render the description.
2. `smoke` installs the wheel, and then the source distribution, into clean
   environments on Python 3.12, 3.13 and 3.14. In each it runs
   `.github/scripts/smoke_test.py`, which checks the installed version and
   package data, runs the README's quick start and validates its run
   record.
3. `testpypi` uploads the files to TestPyPI, then checks that TestPyPI
   serves exactly the files that were built and tested, by their SHA-256.
4. `pypi` waits for a maintainer's approval, then uploads the same files to
   PyPI.
5. `github-release` makes the release on GitHub, with the notes and the
   files attached.

Each upload carries attestations, signed records of the workflow and commit
that built the files, which PyPI shows on the release's page.

## Approve the upload to PyPI

When `testpypi` has passed, the run waits at `pypi`, and GitHub notifies the
reviewers. Open the project page on
[TestPyPI](https://test.pypi.org/project/quollara/) and check what PyPI will
show: the description with its pictures and links, the version, the Python
versions, the extras and the project links. The workflow has already checked
that these files are the ones it tested, so there is no need to install them
from TestPyPI, which could serve other packages under the dependencies'
names.

To publish, open the run in the Actions tab, choose Review deployments,
select `pypi` and approve. To stop, reject it: nothing reaches PyPI.

## When a release stops

PyPI and TestPyPI never accept a version's files twice, even after they
are deleted, so what to do depends on how far the run went.

If the run stopped before `testpypi` uploaded anything, nothing was
published. Fix the problem in a pull request, then delete the tag on GitHub
and on your machine (`git push origin :refs/tags/v0.2.0`, `git tag -d
v0.2.0`; deleting needs an administrator, whom the tag ruleset lets
through), and tag the fixed commit again.

If TestPyPI already has the files, the version number is used. Keep the
tag, fix the problem, and release the fix as the next patch version with
its own changelog heading. A version that reached TestPyPI and not PyPI is
then missing from PyPI's history; the changelog's entry for the next version
says why.

## When a release is broken

A release on PyPI is never deleted, uploaded again or retagged. If it is
broken, yank it on PyPI, under the project's Manage page, with a reason
that says what is wrong and which version to use. A yanked release stays
installable when it is asked for by its exact version, and installers stop
choosing it otherwise. Then release the fix as the next patch version, whose
changelog entry says which release it replaces and why.

## The plugin

The Claude Code plugin in `plugins/quollara` is released apart from the
library, with its own version, changelog and tags, `plugin-v<version>`, as
[its guideline](../plugins/AGENTS.md#versioning) says. Its tags do not start
the release workflow, and the plugin is not published to PyPI.
