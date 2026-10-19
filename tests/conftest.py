"""Shared test configuration."""

from hypothesis import settings

# Generated-data tests are deterministic and keep no example database. The
# default profile is quick; run the thorough one before merging:
#   uv run pytest --hypothesis-profile=thorough
settings.register_profile(
    "fast", max_examples=100, derandomize=True, database=None, deadline=None
)
settings.register_profile(
    "thorough", max_examples=2000, derandomize=True, database=None, deadline=None
)
settings.load_profile("fast")
