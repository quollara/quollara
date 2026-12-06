# quollara.rules

Every rule also takes the check options `name`, `severity`, `description`
and `where`, and most take `mostly`. [Check options](../checks.md) explains
each one.

::: quollara.rules
    options:
      show_root_heading: false
      filters: ["!^_", "!^metrics$", "!^failing_rows$", "!^evaluate$"]
