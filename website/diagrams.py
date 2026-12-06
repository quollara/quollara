"""The docs' diagrams, drawn as SVG in the site's diagram style.

A page places a diagram with a line ``<!-- diagram: parts -->``, which the
site's hooks replace with the SVG when the site is built.

Every diagram uses the same three layers, each with its colour: Declare
(blue) for what you declare, Run (green) for what a run does, and Analyze
(violet) for what you use afterwards. A box shows an icon, its name, its
role and, in the layer's colour, the code you write for it or when it
happens. A hub, the part everything flows through, is filled with its
layer's colour. Along each arrow a light moves in the order of the flow,
one stage after another; it stops for readers who ask for reduced motion.
The styles are in ``docs/assets/stylesheets/quollara.css``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache
from html import escape
from pathlib import Path

HEIGHT = 78
"""The height of every box."""


@dataclass(frozen=True)
class Box:
    """One part of a diagram.

    Attributes:
        layer: ``declare``, ``run`` or ``use``, which sets its colour.
        x: The left edge.
        y: The top edge.
        width: The width.
        title: The part's name.
        icon: The name of a Material Design icon, as Material for MkDocs
            ships it, such as ``database-outline``.
        role: What the part is, in a few words; a hub has none.
        code: The code you write for it, in code type, or None.
        note: When the step happens, such as "when asked", or None.
        hub: Whether everything flows through it; it is then filled.
    """

    layer: str
    x: float
    y: float
    width: float
    title: str
    icon: str
    role: str | None = None
    code: str | None = None
    note: str | None = None
    hub: bool = False

    def left(self) -> tuple[float, float]:
        """Returns the middle of its left side."""
        return self.x, self.y + HEIGHT / 2

    def right(self) -> tuple[float, float]:
        """Returns the middle of its right side."""
        return self.x + self.width, self.y + HEIGHT / 2

    def top(self, at: float = 0.5) -> tuple[float, float]:
        """Returns a point on its top side, ``at`` its width from the left."""
        return self.x + self.width * at, self.y

    def bottom(self, at: float = 0.5) -> tuple[float, float]:
        """Returns a point on its bottom side, ``at`` its width from the left."""
        return self.x + self.width * at, self.y + HEIGHT


@dataclass(frozen=True)
class Arrow:
    """A connection, drawn along an SVG path.

    Attributes:
        path: The SVG path data.
        layer: The layer whose colour its light takes.
        stage: When its light moves, from 1; None for no light.
        dashed: Whether it is the path taken when something fails.
        label: Words beside it, or None.
        label_at: Where its label starts, and its anchor (start or end).
    """

    path: str
    layer: str
    stage: int | None = 1
    dashed: bool = False
    label: str | None = None
    label_at: tuple[float, float, str] = (0, 0, "start")


@dataclass(frozen=True)
class Group:
    """A layer's background, with its name."""

    layer: str
    x: float
    width: float
    label: str


@dataclass(frozen=True)
class Diagram:
    """A whole diagram.

    Attributes:
        width: The width of its view box.
        height: The height of its view box.
        title: Its title, for screen readers.
        description: What it shows, in sentences, for screen readers.
        groups: The layers' backgrounds.
        boxes: The parts.
        arrows: The connections.
    """

    width: float
    height: float
    title: str
    description: str
    groups: list[Group] = field(default_factory=list)
    boxes: list[Box] = field(default_factory=list)
    arrows: list[Arrow] = field(default_factory=list)


def link(start: tuple[float, float], end: tuple[float, float]) -> str:
    """Returns a straight line, or an S-curve when the ends are not aligned."""
    (x1, y1), (x2, y2) = start, end
    if x1 == x2 or y1 == y2:
        return f"M{x1:g} {y1:g} L{x2:g} {y2:g}"
    middle = (x1 + x2) / 2
    return f"M{x1:g} {y1:g} C{middle:g} {y1:g} {middle:g} {y2:g} {x2:g} {y2:g}"


@cache
def _icon(name: str) -> str:
    """Returns the path data of a Material Design icon shipped with the theme."""
    import material

    folder = Path(material.__file__).parent / "templates" / ".icons" / "material"
    found = re.search(r' d="([^"]+)"', (folder / f"{name}.svg").read_text())
    if found is None:
        raise ValueError(f"icon {name!r} has no path")
    return found.group(1)


def render(name: str) -> str:
    """Returns a diagram as HTML: its SVG in a ``qa-diagram`` block.

    Raises:
        KeyError: If there is no diagram of that name.
    """
    diagram = DIAGRAMS[name]
    title, description = f"qa-{name}-title", f"qa-{name}-desc"
    out = [
        '<div class="qa-diagram" markdown="0">',
        f'<svg viewBox="0 0 {diagram.width:g} {diagram.height:g}" role="img" '
        f'aria-labelledby="{title} {description}">',
        f'<title id="{title}">{escape(diagram.title)}</title>',
        f'<desc id="{description}">{escape(diagram.description)}</desc>',
        "<defs>",
    ]
    for layer in ("declare", "run", "use"):
        out.append(
            f'<marker id="qa-{name}-head-{layer}" viewBox="0 0 10 10" refX="9" '
            'refY="5" markerWidth="7" markerHeight="7" orient="auto">'
            f'<path d="M0 0 L10 5 L0 10 z" class="qa-head {layer}"/></marker>'
        )
    out.append("</defs>")
    for group in diagram.groups:
        out.append(
            f'<rect class="qa-group {group.layer}" x="{group.x:g}" y="10" '
            f'width="{group.width:g}" height="{diagram.height - 20:g}" rx="16"/>'
            f'<text class="qa-group-label {group.layer}" x="{group.x + 18:g}" '
            f'y="38">{escape(group.label)}</text>'
        )
    for arrow in diagram.arrows:
        dashed = " dashed" if arrow.dashed else ""
        out.append(
            f'<path class="qa-edge{dashed}" d="{arrow.path}" '
            f'marker-end="url(#qa-{name}-head-{arrow.layer})"/>'
        )
        if arrow.label is not None:
            x, y, anchor = arrow.label_at
            out.append(
                f'<text class="qa-edge-label" x="{x:g}" y="{y:g}" '
                f'text-anchor="{anchor}">{escape(arrow.label)}</text>'
            )
    out.append('<g class="qa-light">')
    for arrow in diagram.arrows:
        if arrow.stage is not None:
            out.append(
                f'<path class="s{arrow.stage} {arrow.layer}" pathLength="100" '
                f'd="{arrow.path}"/>'
            )
    out.append("</g>")
    for box in diagram.boxes:
        out.extend(_box(box))
    out += ["</svg>", "</div>"]
    return "\n".join(out)


def _box(box: Box) -> list[str]:
    """Returns the SVG of one box."""
    kind = f"qa-node {box.layer}" + (" hub" if box.hub else "")
    x, y = box.x, box.y
    out = [
        f'<g class="{kind}">',
        f'<rect x="{x:g}" y="{y:g}" width="{box.width:g}" height="{HEIGHT}" rx="12"/>',
    ]
    if not box.hub:
        out.append(
            f'<rect class="bar" x="{x:g}" y="{y + 14:g}" width="4" '
            f'height="{HEIGHT - 28}" rx="2"/>'
        )
    out.append(
        f'<svg class="icon" x="{x + 16:g}" y="{y + 13:g}" width="22" height="22" '
        f'viewBox="0 0 24 24"><path d="{_icon(box.icon)}"/></svg>'
    )
    out.append(
        f'<text class="t" x="{x + 46:g}" y="{y + 30:g}">{escape(box.title)}</text>'
    )
    lines = [(box.role, "s"), (box.code, "c"), (box.note, "n")]
    shown = [(text, kind) for text, kind in lines if text is not None]
    left = x + 16 if box.hub else x + 46
    for (text, style), line_y in zip(shown, (y + 49, y + 67), strict=False):
        if box.hub:
            line_y = y + 60
        out.append(
            f'<text class="{style}" x="{left:g}" y="{line_y:g}">{escape(text)}</text>'
        )
    out.append("</g>")
    return out


def _parts() -> Diagram:
    """The parts of a run: what you declare, the run, what you use."""
    source = Box(
        "declare",
        30,
        60,
        220,
        "Source",
        "database-outline",
        role="where the data lives",
        code="qa.sources.File",
    )
    delivery = Box(
        "declare",
        30,
        166,
        220,
        "Delivery",
        "package-variant-closed",
        role="the delivery contract",
        code="qa.Delivery",
    )
    checks = Box(
        "declare",
        30,
        272,
        220,
        "Checks",
        "playlist-check",
        role="business requirements",
        code="qa.rules.NotNull",
    )
    suite = Box(
        "declare",
        280,
        166,
        120,
        "Suite",
        "folder-check-outline",
        code="qa.Suite",
        hub=True,
    )
    runtime = Box(
        "run",
        450,
        60,
        200,
        "Runtime",
        "cog-outline",
        role="where checks compute",
        code="PolarsRuntime()",
    )
    run = Box(
        "run",
        450,
        166,
        200,
        "Run",
        "play-circle-outline",
        code="qa.run(...)",
        hub=True,
    )
    result = Box(
        "use",
        700,
        166,
        120,
        "Result",
        "clipboard-check-outline",
        code="RunResult",
        hub=True,
    )
    report = Box(
        "use",
        850,
        60,
        224,
        "Report",
        "file-document-outline",
        role="the full account to share",
        code="qa.report.show",
    )
    record = Box(
        "use",
        850,
        166,
        224,
        "Record",
        "archive-outline",
        role="evidence over time",
        code="result.to_dict()",
    )
    rows = Box(
        "use",
        850,
        272,
        224,
        "Failing rows",
        "table-alert",
        role="rows that broke a check",
        code="qa.FailingRows",
    )
    return Diagram(
        width=1096,
        height=372,
        title="The parts of a Quollara run",
        description=(
            "You declare a source, a delivery and checks, and put them in a "
            "suite. qa.run runs the suite with a runtime and returns a result. "
            "You read the result as a report, keep it as a record, and load its "
            "failing rows."
        ),
        groups=[
            Group("declare", 12, 410, "Declare"),
            Group("run", 432, 236, "Run"),
            Group("use", 686, 406, "Analyze"),
        ],
        boxes=[
            source,
            delivery,
            checks,
            suite,
            runtime,
            run,
            result,
            report,
            record,
            rows,
        ],
        arrows=[
            Arrow(link(source.right(), suite.left()), "declare", 1),
            Arrow(link(delivery.right(), suite.left()), "declare", 1),
            Arrow(link(checks.right(), suite.left()), "declare", 1),
            Arrow(link(suite.right(), run.left()), "run", 2),
            Arrow(link(runtime.bottom(), run.top()), "run", 2),
            Arrow(link(run.right(), result.left()), "use", 3),
            Arrow(link(result.right(), report.left()), "use", 4),
            Arrow(link(result.right(), record.left()), "use", 4),
            Arrow(link(result.right(), rows.left()), "use", 4),
        ],
    )


def _run() -> Diagram:
    """The steps of a run, from the suite to the result."""
    suite = Box(
        "declare",
        32,
        70,
        140,
        "Suite",
        "folder-check-outline",
        code="qa.Suite",
        hub=True,
    )
    find = Box(
        "run",
        216,
        70,
        222,
        "Find the delivery",
        "magnify",
        role="is it there?",
        note="with a delivery",
    )
    read = Box(
        "run",
        468,
        70,
        222,
        "Read the data",
        "database-arrow-down-outline",
        role="one read, every check",
    )
    agreed = Box(
        "run",
        720,
        70,
        222,
        "Check the delivery",
        "package-variant-closed",
        role="columns and row count",
        note="with a delivery",
    )
    compute = Box(
        "run",
        216,
        212,
        222,
        "Compute the checks",
        "playlist-check",
        role="each rule decides",
    )
    capture = Box(
        "run",
        468,
        212,
        222,
        "Load failing rows",
        "table-alert",
        role="rows that broke a check",
        note="when asked",
    )
    clean = Box(
        "run",
        720,
        212,
        222,
        "Clean up",
        "broom",
        role="end the read",
    )
    result = Box(
        "use",
        987,
        212,
        120,
        "Result",
        "clipboard-check-outline",
        code="RunResult",
        hub=True,
    )
    turn = (
        f"M{agreed.bottom(0.3)[0]:g} {agreed.bottom()[1]:g} V178 "
        f"H{compute.top()[0]:g} V{compute.top()[1]:g}"
    )
    stopped_x = agreed.bottom(0.85)[0]
    return Diagram(
        width=1134,
        height=320,
        title="The steps of a Quollara run",
        description=(
            "A run takes a suite. With a delivery, it first finds the delivery. "
            "It reads the data once, then checks that the delivery has the "
            "agreed columns and enough rows. It computes every check on that "
            "read, loads the failing rows when asked, and cleans up. If the "
            "delivery is not as agreed, no check runs and the run cleans up. "
            "The run returns a result."
        ),
        groups=[
            Group("declare", 12, 180, "Declare"),
            Group("run", 200, 758, "Run"),
            Group("use", 972, 150, "Analyze"),
        ],
        boxes=[suite, find, read, agreed, compute, capture, clean, result],
        arrows=[
            Arrow(link(suite.right(), find.left()), "run", 1),
            Arrow(link(find.right(), read.left()), "run", 1),
            Arrow(link(read.right(), agreed.left()), "run", 2),
            Arrow(turn, "run", 2),
            Arrow(link(compute.right(), capture.left()), "run", 3),
            Arrow(link(capture.right(), clean.left()), "run", 3),
            Arrow(link(clean.right(), result.left()), "use", 4),
            Arrow(
                f"M{stopped_x:g} {agreed.bottom()[1]:g} V{clean.top()[1]:g}",
                "run",
                None,
                dashed=True,
                label="not as agreed: no check runs",
                label_at=(stopped_x - 8, 200, "end"),
            ),
        ],
    )


DIAGRAMS = {"parts": _parts(), "run": _run()}
"""Every diagram, by the name a page uses."""
