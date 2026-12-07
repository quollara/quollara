"""The docs' diagrams, drawn as SVG in the site's diagram style.

A page places a diagram with a ``<picture>`` of its two files in
``docs/assets/diagrams``, one for light and one for dark themes, which
GitHub shows. On the site, the hooks replace the picture with the SVG
drawn in the page, which follows the site's own theme. ``uv run --locked
--only-group docs python website/diagrams.py`` writes the files again after a
diagram or its styles change; the site's build stops while they differ from
what this module draws.

The diagrams of how Quollara works use three layers, each with its colour:
Declare (blue) for what you declare, Run (green) for what a run does, and
Analyze (violet) for what you use afterwards; the IR diagram adds Build
nodes (teal) for the nodes a condition builds, and the incident loop guide's
pipeline adds the Producer (amber) that delivers the data. The incident loop instead
gives each of its steps a colour. A box shows an icon, its name, its role
and, in its colour, the code you write for it or what it gives you. A hub,
the part everything flows through, is filled with its colour. A stop is
a numbered step on a line, for steps that a page lists in order. A
light moves along the arrows in the order of the flow, stage by stage, at
one speed on every arrow; it stops for readers who ask for reduced motion.
The styles are in ``docs/assets/stylesheets/quollara.css``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from functools import cache
from html import escape
from pathlib import Path

HEIGHT = 78
"""The height of every box."""

SPEED = 180
"""How far the light moves in a second, in the diagram's units."""

GAP = 48
"""The space between two boxes that an arrow joins."""

RADIUS = 17
"""The radius of a stop's circle."""

PAUSE = 0.15
"""The seconds between one stage's light and the next."""

REST = 1.2
"""The seconds the diagram rests before the light starts again."""

GLOW = 16
"""The length of the light."""


@dataclass(frozen=True)
class Box:
    """One part of a diagram.

    Attributes:
        layer: Its colour's class: a layer (``declare``, ``nodes``, ``run``,
            ``use`` or ``producer``) or an incident loop step (``detect`` to
            ``report``).
        x: The left edge.
        y: The top edge.
        width: The width.
        title: The part's name.
        icon: The name of a Material Design icon, as Material for MkDocs
            ships it, such as ``database-outline``.
        role: What the part is, in a few words; a hub has none.
        code: The code you write for it, in code type, or None; a line
            break in it makes the box taller by a line.
        offer: What it gives you, in the box's colour, or None; a line break
            in it makes the box taller by a line.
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
    offer: str | None = None
    hub: bool = False

    @property
    def height(self) -> float:
        """Its height: taller by a line for each line its code or offer adds."""
        extra = sum(text.count("\n") for text in (self.code, self.offer) if text)
        return HEIGHT + 17 * extra

    def left(self) -> tuple[float, float]:
        """Returns the middle of its left side."""
        return self.x, self.y + self.height / 2

    def right(self) -> tuple[float, float]:
        """Returns the middle of its right side."""
        return self.x + self.width, self.y + self.height / 2

    def top(self, at: float = 0.5) -> tuple[float, float]:
        """Returns a point on its top side, ``at`` its width from the left."""
        return self.x + self.width * at, self.y

    def bottom(self, at: float = 0.5) -> tuple[float, float]:
        """Returns a point on its bottom side, ``at`` its width from the left."""
        return self.x + self.width * at, self.y + self.height


@dataclass(frozen=True)
class Stop:
    """A numbered step on a line: a circle, with its name above or below it.

    Attributes:
        layer: Its colour's class, as a box's.
        x: The centre of its circle.
        y: The centre of its circle, on the line.
        number: The number of the step, as the page's list numbers it.
        title: The step's name.
        role: What the step does, in a few words.
        above: Whether its name is above the line; else it is below.
        code: Its name in code, such as a task's ID, in code type, or None.
    """

    layer: str
    x: float
    y: float
    number: int
    title: str
    role: str
    above: bool = True
    code: str | None = None

    def left(self) -> tuple[float, float]:
        """Returns the left edge of its circle, on the line."""
        return self.x - RADIUS, self.y

    def right(self) -> tuple[float, float]:
        """Returns the right edge of its circle, on the line."""
        return self.x + RADIUS, self.y

    def bottom(self) -> tuple[float, float]:
        """Returns the bottom of its circle."""
        return self.x, self.y + RADIUS


@dataclass(frozen=True)
class Arrow:
    """A connection, drawn along an SVG path.

    Attributes:
        path: The SVG path data.
        layer: The layer whose colour its light takes.
        stage: When its light moves, from 1: the arrows of one stage light
            together, after those of the stage before. None for no light.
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
        stops: The numbered steps on a line.
    """

    width: float
    height: float
    title: str
    description: str
    groups: list[Group] = field(default_factory=list)
    boxes: list[Box] = field(default_factory=list)
    arrows: list[Arrow] = field(default_factory=list)
    stops: list[Stop] = field(default_factory=list)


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
    opening = (
        f'<svg viewBox="0 0 {diagram.width:g} {diagram.height:g}" role="img" '
        f'aria-labelledby="qa-{name}-title qa-{name}-desc">'
    )
    return "\n".join(
        ['<div class="qa-diagram" markdown="0">', opening, *_drawing(name), "</div>"]
    )


def standalone(name: str, scheme: str) -> str:
    """Returns a diagram as an SVG file that holds its own styles.

    The file uses the site's diagram styles in the colours of one theme, and
    fonts that the reader's system has, so GitHub can show it as an image.

    Args:
        name: The diagram's name.
        scheme: ``light`` or ``dark``.

    Raises:
        KeyError: If there is no diagram of that name, or no such scheme.
    """
    diagram = DIAGRAMS[name]
    opening = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{diagram.width:g}" '
        f'height="{diagram.height:g}" viewBox="0 0 {diagram.width:g} '
        f'{diagram.height:g}" role="img" aria-labelledby="qa-{name}-title '
        f'qa-{name}-desc" data-md-color-scheme="{_SCHEMES[scheme]}">'
    )
    drawing = _drawing(name)
    # The site's rules select descendants of a qa-diagram block.
    return "\n".join(
        [
            opening,
            f"<style>{_FILE_STYLE}{_site_style()}</style>",
            '<g class="qa-diagram">',
            *drawing[:-1],
            "</g>",
            drawing[-1],
            "",
        ]
    )


_SCHEMES = {"light": "default", "dark": "slate"}
"""The site's colour scheme for each theme of a standalone file."""

_FILE_STYLE = """
svg { font-family: Roboto, -apple-system, BlinkMacSystemFont, "Segoe UI",
  Helvetica, Arial, sans-serif; overflow: visible; }
svg { --md-code-font-family: "Roboto Mono", ui-monospace, SFMono-Regular,
  Menlo, Consolas, monospace; }
[data-md-color-scheme="default"] { --md-default-fg-color: rgba(0, 0, 0, .87);
  --md-default-fg-color--light: rgba(0, 0, 0, .54); }
[data-md-color-scheme="slate"] {
  --md-default-fg-color: hsla(215, 15%, 90%, .82);
  --md-default-fg-color--light: hsla(215, 15%, 90%, .56); }
"""
"""What a standalone file needs that the site's theme otherwise gives."""

STYLESHEET = Path(__file__).resolve().parent.parent / (
    "docs/assets/stylesheets/quollara.css"
)
"""The site's stylesheet, whose diagram section the standalone files copy."""

FILES = Path(__file__).resolve().parent.parent / "docs" / "assets" / "diagrams"
"""Where the standalone files are, named ``NAME-light.svg`` and ``NAME-dark.svg``."""


def _site_style() -> str:
    """Returns the diagram section of the site's stylesheet."""
    css = STYLESHEET.read_text(encoding="utf-8")
    start = css.index("/* Drawn diagrams")
    end = css.index("/* Navigation")
    # On the site the rule sizes the page's SVG; a file sizes itself.
    return css[start:end].replace(
        ".qa-diagram svg { width: 100%; height: auto; ", ".qa-diagram { "
    )


def _drawing(name: str) -> list[str]:
    """Returns the content of a diagram's SVG, and its closing tag."""
    diagram = DIAGRAMS[name]
    title, description = f"qa-{name}-title", f"qa-{name}-desc"
    out = [
        f'<title id="{title}">{escape(diagram.title)}</title>',
        f'<desc id="{description}">{escape(diagram.description)}</desc>',
        "<defs>",
    ]
    for layer in sorted({arrow.layer for arrow in diagram.arrows}):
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
    out.extend(_light(name, diagram.arrows))
    for box in diagram.boxes:
        out.extend(_box(box))
    for stop in diagram.stops:
        out.extend(_stop(stop))
    out.append("</svg>")
    return out


def _light(name: str, arrows: list[Arrow]) -> list[str]:
    """Returns the light along the arrows, and the timing that moves it.

    The light moves at one speed on every arrow, so it takes longer along a
    longer arrow.
    Each stage starts when the stage before has finished, and the whole
    cycle repeats after a rest. Each path gets its own keyframes, since its
    share of the cycle depends on its length.
    """
    lit = sorted((a for a in arrows if a.stage is not None), key=_stage)
    lengths = [_length(arrow.path) for arrow in lit]
    seconds = [length / SPEED for length in lengths]
    starts, time = [], 0.0
    for stage in sorted({_stage(arrow) for arrow in lit}):
        here = [i for i, arrow in enumerate(lit) if _stage(arrow) == stage]
        for i in here:
            starts.append((i, time))
        time += max(seconds[i] for i in here) + PAUSE
    cycle = time + REST
    style, paths = [], []
    for i, start in sorted(starts):
        length, key = lengths[i], f"qa-{name}-light-{i}"
        begin = 100 * start / cycle
        end = 100 * (start + seconds[i]) / cycle
        style.append(
            f"@keyframes {key} {{"
            f" 0%, {begin:.2f}% {{ stroke-dashoffset: {GLOW}; opacity: 0; }}"
            f" {begin + 0.01:.2f}% {{ stroke-dashoffset: {GLOW}; opacity: 1; }}"
            f" {end:.2f}% {{ stroke-dashoffset: {-length:.1f}; opacity: 1; }}"
            f" {end + 0.01:.2f}%, 100% {{ opacity: 0; }} }}"
        )
        paths.append(
            f'<path class="{lit[i].layer}" d="{lit[i].path}" style="'
            f"stroke-dasharray: {GLOW} {length + GLOW:.1f}; "
            f'animation: {key} {cycle:.2f}s linear infinite"/>'
        )
    return ["<style>", *style, "</style>", '<g class="qa-light">', *paths, "</g>"]


def _stage(arrow: Arrow) -> int:
    """Returns an arrow's stage, for an arrow that has one."""
    assert arrow.stage is not None
    return arrow.stage


def _length(path: str) -> float:
    """Returns the length of SVG path data made of M, L, H, V and C."""
    tokens = re.findall(r"[MLHVC]|-?[\d.]+", path)
    length, x, y, i = 0.0, 0.0, 0.0, 0
    while i < len(tokens):
        command = tokens[i]
        numbers = []
        i += 1
        while i < len(tokens) and tokens[i] not in "MLHVC":
            numbers.append(float(tokens[i]))
            i += 1
        if command == "M":
            x, y = numbers
            continue
        if command == "H":
            points = [(numbers[0], y)]
        elif command == "V":
            points = [(x, numbers[0])]
        elif command == "L":
            points = [(numbers[0], numbers[1])]
        else:
            points = _curve((x, y), *zip(numbers[::2], numbers[1::2], strict=True))
        for point in points:
            length += ((point[0] - x) ** 2 + (point[1] - y) ** 2) ** 0.5
            x, y = point
    return length


def _curve(
    start: tuple[float, float], *controls: tuple[float, float]
) -> list[tuple[float, float]]:
    """Returns points along a cubic Bézier curve, in order, ending at its end."""
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = start, *controls
    points = []
    for step in range(1, 33):
        t = step / 32
        u = 1 - t
        points.append(
            (
                u**3 * x0 + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t**3 * x3,
                u**3 * y0 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t**3 * y3,
            )
        )
    return points


def _stop(stop: Stop) -> list[str]:
    """Returns the SVG of one stop: its circle, number, name, role and code."""
    x, y = stop.x, stop.y
    lines = [(stop.title, "t"), (stop.role, "s")]
    if stop.code is not None:
        lines.append((stop.code, "c"))
    first = y - 32 - 19 * (len(lines) - 1) if stop.above else y + 44
    out = [
        f'<g class="qa-stop {stop.layer}">',
        f'<circle cx="{x:g}" cy="{y:g}" r="{RADIUS}"/>',
        f'<text class="n" x="{x:g}" y="{y + 5:g}" text-anchor="middle">'
        f"{stop.number}</text>",
    ]
    for i, (text, style) in enumerate(lines):
        out.append(
            f'<text class="{style}" x="{x:g}" y="{first + 20 * i:g}" '
            f'text-anchor="middle">{escape(text)}</text>'
        )
    out.append("</g>")
    return out


def _box(box: Box) -> list[str]:
    """Returns the SVG of one box."""
    kind = f"qa-node {box.layer}" + (" hub" if box.hub else "")
    x, y = box.x, box.y
    out = [
        f'<g class="{kind}">',
        f'<rect x="{x:g}" y="{y:g}" width="{box.width:g}" '
        f'height="{box.height:g}" rx="12"/>',
    ]
    if not box.hub:
        out.append(
            f'<rect class="bar" x="{x:g}" y="{y + 14:g}" width="4" '
            f'height="{box.height - 28:g}" rx="2"/>'
        )
    out.append(
        f'<svg class="icon" x="{x + 16:g}" y="{y + 13:g}" width="22" height="22" '
        f'viewBox="0 0 24 24"><path d="{_icon(box.icon)}"/></svg>'
    )
    out.append(
        f'<text class="t" x="{x + 46:g}" y="{y + 30:g}">{escape(box.title)}</text>'
    )
    lines = [(box.role, "s")]
    lines += [(line, "c") for line in (box.code or "").splitlines()]
    lines += [(line, "o") for line in (box.offer or "").splitlines()]
    shown = [(text, kind) for text, kind in lines if text is not None]
    left = x + 16 if box.hub else x + 46
    tops = (y + 49, y + 67, *(y + 84 + 17 * i for i in range(len(shown))))
    for (text, style), line_y in zip(shown, tops, strict=False):
        if box.hub:
            line_y = y + 60
        out.append(
            f'<text class="{style}" x="{left:g}" y="{line_y:g}">{escape(text)}</text>'
        )
    out.append("</g>")
    return out


def _parts() -> Diagram:
    """The parts of a run: what you declare, the run, what you use."""
    lines = (60, 60 + HEIGHT + GAP, 60 + 2 * (HEIGHT + GAP))
    hub, engine = 30 + 220 + GAP, 30 + 220 + GAP + 120 + GAP
    answer = engine + 200 + GAP
    uses = answer + 120 + GAP
    source = Box(
        "declare",
        30,
        lines[0],
        220,
        "Source",
        "database-outline",
        role="where the data lives",
        code="qa.sources.File",
    )
    delivery = Box(
        "declare",
        30,
        lines[1],
        220,
        "Delivery",
        "package-variant-closed",
        role="the delivery contract",
        code="qa.Delivery",
    )
    checks = Box(
        "declare",
        30,
        lines[2],
        220,
        "Checks",
        "playlist-check",
        role="business requirements",
        code="qa.rules.NotNull",
    )
    suite = Box(
        "declare",
        hub,
        lines[1],
        120,
        "Suite",
        "folder-check-outline",
        code="qa.Suite",
        hub=True,
    )
    runtime = Box(
        "run",
        engine,
        lines[0],
        200,
        "Runtime",
        "cog-outline",
        role="where checks compute",
        code="PolarsRuntime()",
    )
    run = Box(
        "run",
        engine,
        lines[1],
        200,
        "Run",
        "play-circle-outline",
        code="qa.run(...)",
        hub=True,
    )
    result = Box(
        "use",
        answer,
        lines[1],
        120,
        "Result",
        "clipboard-check-outline",
        code="RunResult",
        hub=True,
    )
    report = Box(
        "use",
        uses,
        lines[0],
        224,
        "Report",
        "file-document-outline",
        role="the full account to share",
        code="qa.report.show",
    )
    record = Box(
        "use",
        uses,
        lines[1],
        224,
        "Record",
        "archive-outline",
        role="evidence over time",
        code="result.to_dict()",
    )
    rows = Box(
        "use",
        uses,
        lines[2],
        224,
        "Failing rows",
        "table-alert",
        role="rows that broke a check",
        code="qa.FailingRows",
    )
    return Diagram(
        width=uses + 224 + 28,
        height=lines[2] + HEIGHT + 32,
        title="The parts of a Quollara run",
        description=(
            "You declare a source, a delivery and checks, and put them in a "
            "suite. qa.run runs the suite with a runtime and returns a result. "
            "You read the result as a report, keep it as a record, and load its "
            "failing rows."
        ),
        groups=[
            Group("declare", 12, hub + 120 + 16 - 12, "Declare"),
            Group("run", engine - 16, 200 + 32, "Run"),
            Group("use", answer - 16, uses + 224 + 16 - (answer - 16), "Analyze"),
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
    """The steps of a run, from the suite to the result.

    The steps are numbered stops on one line, as the page's list numbers
    them, so the order reads left to right and every part of the line is as
    long as the others. The path taken when the delivery is not as agreed
    bypasses the checks, under the line, to Clean up.
    """
    line, segment, spacing = 170, 98, 148
    suite = Box(
        "declare",
        28,
        line - HEIGHT / 2,
        120,
        "Suite",
        "folder-check-outline",
        code="qa.Suite",
        hub=True,
    )
    first = suite.x + suite.width + segment + RADIUS
    steps = [
        ("Find the delivery", "arrived on time, up to date", True),
        ("Read the data", "readable, not corrupt", False),
        ("Check the delivery", "schema and row count", True),
        ("Compute the checks", "business requirements", False),
        ("Load failing rows", "rows that broke a check", True),
        ("Clean up", "nothing left behind", True),
    ]
    stops = [
        Stop("run", first + spacing * i, line, i + 1, title, role, above)
        for i, (title, role, above) in enumerate(steps)
    ]
    result = Box(
        "use",
        stops[-1].x + RADIUS + segment,
        line - HEIGHT / 2,
        120,
        "Result",
        "clipboard-check-outline",
        code="RunResult",
        hub=True,
    )
    agreed, clean = stops[2], stops[5]
    under = line + 105
    bypass = (
        f"M{agreed.bottom()[0]:g} {agreed.bottom()[1]:g} V{under - 16:g} "
        f"C{agreed.x:g} {under - 7:g} {agreed.x + 7:g} {under:g} "
        f"{agreed.x + 16:g} {under:g} H{clean.x - 16:g} "
        f"C{clean.x - 7:g} {under:g} {clean.x:g} {under - 7:g} "
        f"{clean.x:g} {under - 16:g} V{clean.bottom()[1]:g}"
    )
    ends = [suite.right(), *(p for stop in stops for p in (stop.left(), stop.right()))]
    ends.append(result.left())
    segments = list(zip(ends[::2], ends[1::2], strict=True))
    return Diagram(
        width=result.x + result.width + 28,
        height=under + 45,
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
            Group("declare", 12, suite.width + 32 + 4, "Declare"),
            Group(
                "run",
                suite.x + suite.width + 32,
                result.x - 32 - (suite.x + suite.width + 32),
                "Run",
            ),
            Group("use", result.x - 16, result.width + 32, "Analyze"),
        ],
        boxes=[suite, result],
        stops=stops,
        arrows=[
            *(
                Arrow(link(start, end), "run" if i < 6 else "use", i + 1)
                for i, (start, end) in enumerate(segments)
            ),
            Arrow(
                bypass,
                "run",
                None,
                dashed=True,
                label="not as agreed: no check runs",
                label_at=((agreed.x + clean.x) / 2, under + 22, "middle"),
            ),
        ],
    )


def _ring(
    centre: tuple[float, float],
    radii: tuple[float, float],
    angles: tuple[float, float],
    avoid: tuple[Box, Box],
) -> str:
    """Returns an arc of an ellipse between two angles, outside two boxes."""
    (cx, cy), (rx, ry), (start, end) = centre, radii, angles
    points = []
    for step in range(97):
        angle = math.radians(start + (end - start) * step / 96)
        x, y = cx + rx * math.cos(angle), cy + ry * math.sin(angle)
        inside = any(
            box.x - 10 <= x <= box.x + box.width + 10
            and box.y - 10 <= y <= box.y + box.height + 10
            for box in avoid
        )
        if not inside:
            points.append(f"{x:.1f} {y:.1f}")
    return "M" + " L".join(points)


def _loop() -> Diagram:
    """The data incident loop, and what Quollara gives each step."""
    centre, radii, width = (500.0, 285.0), (335.0, 205.0), 280
    steps = [
        (
            "detect",
            "Detect",
            "bell-ring-outline",
            "Find out before consumers do",
            "a run checks each delivery",
        ),
        (
            "triage",
            "Triage",
            "directions-fork",
            "Identify the type of failure",
            "contract, requirement or check",
        ),
        (
            "diagnose",
            "Diagnose",
            "microscope",
            "Find the exact cause",
            "the cause and the failing rows",
        ),
        (
            "resolve",
            "Resolve",
            "wrench-check-outline",
            "Close the incident with evidence",
            "a full report to share",
        ),
        (
            "prevent",
            "Prevent",
            "shield-check-outline",
            "Stop it from coming back",
            "define a check and verify it\nexactly implements the intent",
        ),
        (
            "report",
            "Report",
            "chart-line",
            "Show how datasets are doing",
            "a long-run history to analyze",
        ),
    ]
    angles = [-90 + 60 * i for i in range(len(steps))]
    boxes = []
    for (layer, title, icon, role, offer), angle in zip(steps, angles, strict=True):
        box = Box(layer, 0, 0, width, title, icon, role=role, offer=offer)
        x = centre[0] + radii[0] * math.cos(math.radians(angle))
        y = centre[1] + radii[1] * math.sin(math.radians(angle))
        boxes.append(replace(box, x=x - width / 2, y=y - box.height / 2))
    arrows = []
    for i, box in enumerate(boxes):
        after = boxes[(i + 1) % len(boxes)]
        path = _ring(centre, radii, (angles[i], angles[i] + 60), (box, after))
        arrows.append(Arrow(path, after.layer, i + 1))
    return Diagram(
        width=1000,
        height=570,
        title="The data incident loop",
        description=(
            "Six steps in a loop. Detect: find out before consumers do; a run "
            "checks each delivery. Triage: identify the type of failure; the "
            "result says whether the contract, a requirement or a check "
            "failed. Diagnose: find the exact cause, with the failing rows. "
            "Resolve: close the incident with evidence, from a full report. "
            "Prevent: stop it from coming back: define a check and verify it "
            "exactly implements the intent. Report: show how datasets are "
            "doing, from a long-run history to analyze over time."
        ),
        boxes=boxes,
        arrows=arrows,
    )


def _around(start: tuple[float, float], end: tuple[float, float], turn: float) -> str:
    """Returns an S-curve that turns at ``turn``, to pass beside the boxes."""
    (x1, y1), (x2, y2) = start, end
    if y1 == y2:
        return link(start, end)
    return f"M{x1:g} {y1:g} C{turn:g} {y1:g} {turn:g} {y2:g} {x2:g} {y2:g}"


def _ir() -> Diagram:
    """A condition from the Python you write, to its nodes, to each engine.

    Each runtime's box shows what it writes for the condition, as its own
    translation gives it, in the code's own words. The light goes from the
    Python into the nodes, then from the nodes to every runtime at once; the
    lines within the tree show its structure, not a step, and stay unlit.
    """
    python = Box(
        "declare",
        28,
        146,
        262,
        "Python",
        "language-python",
        role="what you write",
        code='ir.col("shipped_at")\n.ge(ir.col("created_at"))',
    )
    compare = Box(
        "nodes",
        422,
        60,
        200,
        "compare",
        "code-greater-than-or-equal",
        role="true or false",
        code="op: ge",
    )
    shipped = Box(
        "nodes",
        330,
        236,
        186,
        "col",
        "table-column",
        role="a column",
        code="name: shipped_at",
    )
    created = Box(
        "nodes",
        528,
        236,
        186,
        "col",
        "table-column",
        role="a column",
        code="name: created_at",
    )
    polars = Box(
        "run",
        762,
        60,
        404,
        "PolarsRuntime",
        "cog-outline",
        role="a Polars expression",
        code='pl.col("shipped_at") >= pl.col("created_at")',
    )
    postgres = Box(
        "run",
        762,
        166,
        404,
        "PostgreSQLRuntime",
        "database-outline",
        role="SQL in PostgreSQL's dialect",
        code='"shipped_at" >= "created_at"',
    )
    bigquery = Box(
        "run",
        762,
        272,
        404,
        "BigQueryRuntime",
        "cloud-outline",
        role="SQL in BigQuery's dialect",
        code="`shipped_at` >= `created_at`",
    )
    return Diagram(
        width=1198,
        height=372,
        title="A condition from Python, to its nodes, to each engine",
        description=(
            'In Python you write ir.col("shipped_at").ge(ir.col("created_at")). '
            "This builds a tree of nodes: a compare node with the operator ge, "
            "and two col nodes, for shipped_at and created_at. When a suite "
            "runs, the run checks the nodes against the column types of the "
            "data, and the runtime translates them for its engine: Polars "
            'writes pl.col("shipped_at") >= pl.col("created_at"), PostgreSQL '
            'writes "shipped_at" >= "created_at", and BigQuery writes '
            "`shipped_at` >= `created_at`."
        ),
        groups=[
            Group("declare", 12, 294, "Declare"),
            Group("nodes", 318, 412, "Build nodes"),
            Group("run", 742, 444, "Translate"),
        ],
        boxes=[python, compare, shipped, created, polars, postgres, bigquery],
        arrows=[
            Arrow(link(python.right(), compare.left()), "nodes", 1),
            Arrow(link(compare.bottom(0.3), shipped.top()), "nodes", None),
            Arrow(link(compare.bottom(0.7), created.top()), "nodes", None),
            *(
                Arrow(_around(compare.right(), engine.left(), 738), "run", 2)
                for engine in (polars, postgres, bigquery)
            ),
        ],
    )


def _pipeline() -> Diagram:
    """The incident loop guide's pipeline: a check where data lands, and after.

    The DAG's tasks are numbered stops on one line, as the page's list
    numbers them, between the producer's file and the consumers' dashboard.
    Both checks save their records to the box under the line.
    """
    line, segment = 150, 136
    spacing = segment + 2 * RADIUS
    trips = Box(
        "producer",
        28,
        line - HEIGHT / 2,
        184,
        "Trip file",
        "truck-delivery-outline",
        role="a day's trips, by 06:00",
    )
    first = trips.x + trips.width + segment + RADIUS
    tasks = [
        ("Check the landed file", "contract and requirements", "check_landing"),
        ("Load the trips", "into the lake", "load"),
        ("Check the lake", "requirements, after the load", "check_lake"),
    ]
    stops = [
        Stop("run", first + spacing * i, line, i + 1, title, role, code=code)
        for i, (title, role, code) in enumerate(tasks)
    ]
    landing, load, lake = stops
    records = Box(
        "run",
        load.x - 100,
        line + 70,
        200,
        "Run records",
        "file-document-multiple-outline",
        role="one for each check",
        offer="same delivery key",
    )
    dashboard = Box(
        "use",
        lake.x + RADIUS + segment,
        line - HEIGHT / 2,
        232,
        "Dashboard",
        "monitor-dashboard",
        role="the trips, usable by 07:00",
    )
    middle = records.y + records.height / 2
    saved_from_landing = (
        f"M{landing.x:g} {landing.bottom()[1]:g} "
        f"C{landing.x:g} {middle:g} {landing.x:g} {middle:g} "
        f"{records.x:g} {middle:g}"
    )
    saved_from_lake = (
        f"M{lake.x:g} {lake.bottom()[1]:g} "
        f"C{lake.x:g} {middle:g} {lake.x:g} {middle:g} "
        f"{records.x + records.width:g} {middle:g}"
    )
    pipeline = trips.x + trips.width + 32
    return Diagram(
        width=dashboard.x + dashboard.width + 28,
        height=records.y + records.height + 32,
        title="The team's pipeline of green taxi trips",
        description=(
            "The producer writes the file of a day's trips by 06:00. The DAG "
            "green_trips_daily then takes three steps. Its task check_landing "
            "checks the landed file against the data contract and the business "
            "requirements. Its task load loads the trips into the lake, and its "
            "task check_lake checks the trips in the lake against the business "
            "requirements. The consumers' dashboard uses the trips by 07:00. "
            "Each check saves a run record, and the records of both checks "
            "have the same delivery key."
        ),
        groups=[
            Group("producer", 12, trips.width + 32 + 4, "Producer"),
            Group(
                "run",
                pipeline,
                dashboard.x - 32 - pipeline,
                "Pipeline: green_trips_daily",
            ),
            Group("use", dashboard.x - 16, dashboard.width + 32, "Consumer"),
        ],
        boxes=[trips, records, dashboard],
        stops=stops,
        arrows=[
            Arrow(link(trips.right(), landing.left()), "run", 1),
            Arrow(saved_from_landing, "run", 2),
            Arrow(link(landing.right(), load.left()), "run", 2),
            Arrow(link(load.right(), lake.left()), "run", 3),
            Arrow(saved_from_lake, "run", 4),
            Arrow(link(lake.right(), dashboard.left()), "use", 4),
        ],
    )


def _answers() -> Diagram:
    """The incident loop guide's report: records and the team's data, joined."""
    records = Box(
        "run",
        28,
        245.5,
        254,
        "Record tables",
        "table-multiple",
        role="what happened, run by run",
        code="runs\ndelivery_steps\ncheck_results\nsource_files",
    )
    calendar = Box(
        "declare",
        330,
        170,
        250,
        "Calendar",
        "calendar-clock",
        role="what the team expects",
        code="file_due_at\nusable_due_at",
    )
    incidents = Box(
        "declare",
        330,
        355,
        250,
        "Incidents",
        "alert-circle-outline",
        role="what the team handled",
        code="opened_at\nresolved_at",
    )
    join = Box("use", 640, 271, 104, "SQL", "table-search", hub=True)
    roles = [
        ("Operations", "bell-ring-outline", "usable this morning?"),
        ("Data owners", "handshake-outline", "contract and service level"),
        ("Engineers", "wrench-outline", "trends and blind spots"),
        ("Management", "chart-line", "health, week by week"),
        ("Audit", "clipboard-text-search-outline", "what exactly ran"),
    ]
    answers = [
        Box("use", 800, 70 + 100 * i, 270, title, icon, role=role)
        for i, (title, icon, role) in enumerate(roles)
    ]
    return Diagram(
        width=1100,
        height=568,
        title="From records to answers",
        description=(
            "The record tables say what happened, run by run. The team's own "
            "tables say what it expected, in a calendar of due times, and what "
            "it handled, in a table of incidents. SQL joins them to answer "
            "each role: operations, data owners, engineers, management and "
            "audit."
        ),
        groups=[
            Group("run", 12, 286, "Quollara's records"),
            Group("declare", 314, 282, "The team's data"),
            Group("use", 612, 476, "Answers"),
        ],
        boxes=[records, calendar, incidents, join, *answers],
        arrows=[
            Arrow(link(records.right(), join.left()), "use", 1),
            Arrow(link(calendar.right(), join.left()), "use", 1),
            Arrow(link(incidents.right(), join.left()), "use", 1),
            *(Arrow(link(join.right(), answer.left()), "use", 2) for answer in answers),
        ],
    )


DIAGRAMS = {
    "parts": _parts(),
    "run": _run(),
    "loop": _loop(),
    "ir": _ir(),
    "pipeline": _pipeline(),
    "answers": _answers(),
}
"""Every diagram, by the name a page uses."""

PICTURE = re.compile(
    r'<picture>\n<source media="\(prefers-color-scheme: dark\)" '
    r'srcset="(?P<folder>[^"]*?assets/diagrams/)(?P<name>[a-z_]+)-dark\.svg">\n'
    r'<img src="(?P=folder)(?P=name)-light\.svg" alt="[^"]+">\n</picture>'
)
"""A page's picture of a diagram, as GitHub shows it."""


def stale() -> list[Path]:
    """Returns the standalone files that are missing or differ from the drawing."""
    return [
        path
        for name in DIAGRAMS
        for scheme in _SCHEMES
        if not (path := FILES / f"{name}-{scheme}.svg").is_file()
        or path.read_text(encoding="utf-8") != standalone(name, scheme)
    ]


def write() -> None:
    """Writes the standalone file of every diagram, in each theme."""
    FILES.mkdir(parents=True, exist_ok=True)
    for name in DIAGRAMS:
        for scheme in _SCHEMES:
            path = FILES / f"{name}-{scheme}.svg"
            path.write_text(standalone(name, scheme), encoding="utf-8")


if __name__ == "__main__":
    write()
