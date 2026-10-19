"""Reports that turn a run result into readable or machine-readable output.

Every report is a function of a ``RunResult``, and depends only on the result
model in ``quollara.core``. ``to_<format>()`` returns the report.

Example::

    result = qa.run(suite)
    report = qa.report.to_json(result)
"""

from quollara.report._json import to_json

__all__ = ["to_json"]
