"""CKAN open-data portals: their files and datastore tables, as datasets.

Example:
    ```python
    portal = qa.sources.Ckan("https://ckan.example.org")
    portal.resources("orders")                    # what the dataset offers
    orders = portal.resource("3f2a9c1e-…", name="orders")
    ```
"""

from quollara.sources.ckan._portal import Ckan, CkanResource, ResourceKind

__all__ = ["Ckan", "CkanResource", "ResourceKind"]
