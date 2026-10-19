# Quollara

Quollara is a Python SDK for defining and running data-quality checks on any data source.

## Development

Requires [uv](https://docs.astral.sh/uv/).

```sh
uv sync                              # create the environment
uv run pre-commit install            # install the git hooks
uv run pytest                        # fast test suite
uv run pytest -m integration         # tests that need network or external services
uv run pre-commit run --all-files    # all checks
```
