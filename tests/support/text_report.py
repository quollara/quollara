"""Reading the text report's labeled sections, for tests."""

import re


def section(text: str, title: str) -> dict[str, str]:
    """Returns a section's fields by label; a folded value is joined back up.

    Args:
        text: The text report.
        title: The section's title, such as ``"Data"``.
    """
    lines = [line.rstrip() for line in text.splitlines()]
    fields: dict[str, str] = {}
    label = ""
    for line in lines[lines.index(title) + 1 :]:
        if not line.startswith("  "):
            break
        if line[2] == " ":
            fields[label] += line.strip()
        else:
            label, value = re.split(r" {2,}", line.strip(), maxsplit=1)
            fields[label] = value
    return fields
