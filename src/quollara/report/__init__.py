"""Reports that turn a run result into readable or machine-readable output.

Every report accepts a ``RunResult`` or a decoded current-version JSON
document. ``to_<format>()`` returns the report, and ``show()`` displays it.
Saved documents are validated and rendered without reading their sources.

Example:
    ```python
    result = qa.run(suite, runtime=PolarsRuntime())
    qa.report.show(result)                 # in a terminal, or as HTML in a notebook
    logger.info("%s", qa.report.to_text(result))
    report = qa.report.to_json(result)     # a versioned JSON document
    page = qa.report.to_html(result)       # a self-contained HTML page
    ```
"""

# Reports depend only on the result model; the import contracts enforce it.
from quollara.report import _notebook
from quollara.report._console import show, to_text
from quollara.report._html import fragment, to_html
from quollara.report._json import to_json

__all__ = ["show", "to_html", "to_json", "to_text"]

# Inside IPython, a result alone in a cell shows its report.
_notebook.register_display(html=fragment, text=to_text)
