# Project Guideline for Agents

## Package management and builds

Use `uv` to manage dependencies and environments, run project commands, and build with `uv build`. Declare dependencies in `pyproject.toml`, separate runtime and development dependencies, and commit `uv.lock`; do not edit it manually. Keep dependency changes scoped to the task. Use `--locked` with `uv sync` and `uv run` in CI.

## Docstrings

Use [Google-style docstrings](https://google.github.io/styleguide/pyguide.html#38-comments-and-docstrings) to explain purpose, arguments, side effects, return value, and error raised.

## Unit testing

Use `pytest` to test observable behavior rather than implementation details. Keep tests focused, fast, deterministic, and independent. Cover meaningful success, boundary, and failure cases, and add regression tests for bug fixes. Use small fixtures, parametrization, and built-in helpers where appropriate. Validate each increment with relevant tests and run affected suites before completing work. Report checks run and any validation gaps.

## Mocking

Keep the behavior under test real. Mock only boundaries that need isolation or control, such as external services or time; prefer real collaborators or lightweight implementations when practical. Name mock objects and fixtures `mock_<dependency>` and lightweight implementations descriptively, such as `InMemoryRepository`. Patch names where the code under test looks them up, and prefer autospecced mocks with realistic return values. Assert interactions only when they are part of the intended contract. Use separate integration tests to validate real adapters.

## Pre-commit hooks

Manage `pre-commit` and check tools as development dependencies in `pyproject.toml`, locked in `uv.lock`. Define `repo: local` hooks that invoke tools through `uv run --locked` in the project environment, without separate hook environments.

Keep commit-time checks fast and scoped to relevant changed files using file/type filters and matching filename arguments. Install hooks with `uv run pre-commit install`. Validate changes with `uv run pre-commit run --files <paths>`; use `--all-files` in CI and when tooling or configuration changes require broader validation. Review automatic fixes and resolve failures rather than bypassing hooks. Keep slow or service-dependent tests separate.
