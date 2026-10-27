"""Portable regular expressions rewritten for Java's regex engine."""

import re


def java_pattern(pattern: str, *, unix_lines: bool) -> str:
    r"""Rewrites a pattern the IR accepts so that Java matches what Python does.

    ``^`` and ``$`` become explicit: they match only at the ends of the string,
    or next to a newline under the multiline flag, and never before a final
    newline. Named groups become plain groups, which matter only to
    backreferences, and Java restricts group names differently. ``\U``
    escapes become ``\x{...}``, and ``\v`` the vertical tab alone. Escapes
    and character classes are otherwise kept as written.

    Args:
        pattern: A pattern that passed the IR's portability check.
        unix_lines: Whether to set Java's UNIX_LINES flag, so that only a
            newline ends a line. Spark needs it; Trino rejects the flag and
            already ends lines at newlines alone.

    Returns:
        The Java pattern.
    """
    out, index, in_class = ["(?d)"] if unix_lines else [], 0, False
    multiline = False
    groups: list[bool] = []
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            escaped = pattern[index + 1 : index + 2]
            if escaped == "U":
                out.append(r"\x{" + pattern[index + 2 : index + 10] + "}")
                index += 10
                continue
            out.append(r"\x0b" if escaped == "v" else pattern[index : index + 2])
            index += 2
            continue
        if in_class:
            in_class = char != "]"
        elif char == "[":
            end = index + 1
            end += pattern.startswith("^", end)
            end += pattern.startswith("]", end)
            out.append(pattern[index:end])
            index, in_class = end, True
            continue
        elif char == "(":
            if pattern.startswith("(?P<", index):
                groups.append(multiline)
                index = pattern.index(">", index) + 1
                out.append("(?:")
                continue
            flags = re.match(r"\(\?([ms]*)(?:-([ms]+))?([:)])", pattern[index:])
            if flags:
                if flags[3] == ":":
                    groups.append(multiline)
                if "m" in flags[1]:
                    multiline = True
                if "m" in (flags[2] or ""):
                    multiline = False
                out.append(flags[0])
                index += len(flags[0])
                continue
            groups.append(multiline)
        elif char == ")":
            multiline = groups.pop()
        elif char == "^":
            # Java's multiline ^ omits the empty line after a final newline.
            char = r"(?:\A|(?<=\n))" if multiline else r"\A"
        elif char == "$":
            char = r"(?:\z|(?=\n))" if multiline else r"\z"
        out.append(char)
        index += 1
    return "".join(out)
