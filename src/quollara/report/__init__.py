"""Reports that turn a run result into readable or machine-readable output.

Every report is a function of a ``RunResult``, and depends only on the result
model in ``quollara.core``. ``to_<format>()`` returns the report, and
``show()`` displays it.

Example::

    result = qa.run(suite)
    qa.report.show(result)                 # a table in the terminal or notebook
    logger.info("%s", qa.report.to_text(result))
    report = qa.report.to_json(result)     # a versioned JSON document
    page = qa.report.to_html(result)       # a self-contained HTML page
"""

from quollara.report._console import show, to_text
from quollara.report._html import to_html
from quollara.report._json import to_json

__all__ = ["show", "to_html", "to_json", "to_text"]
