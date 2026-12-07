"""Saves the Report page's charts in the site's light and dark themes.

A chart is drawn by a function of a theme's colours, so each theme gets its
own file, ``NAME-light.svg`` and ``NAME-dark.svg``, as the page shows them.
The colours come from a palette checked for colour-blind readers.
"""

from collections.abc import Callable
from dataclasses import dataclass

import altair as alt


@dataclass(frozen=True)
class Colors:
    """The colours of a chart in one theme.

    Attributes:
        text: Legends.
        muted: Axes, and words beside the data.
        grid: Grid lines.
        series: The measure, or the first kind of thing.
        other: The second kind of thing.
        calm: What needs no attention, such as a morning on time.
    """

    text: str
    muted: str
    grid: str
    series: str
    other: str
    calm: str


THEMES = {
    "light": Colors(
        text="#191919",
        muted="#666666",
        grid="#e5e5e5",
        series="#257de0",
        other="#f47230",
        calm="#e9e9e9",
    ),
    "dark": Colors(
        text="#efefef",
        muted="#9c9c9c",
        grid="#333333",
        series="#338ced",
        other="#e76624",
        calm="#2e3138",
    ),
}
"""The colours of each theme, by the theme's name."""


def save(draw: Callable[[Colors], alt.TopLevelMixin], name: str) -> None:
    """Saves a chart in each theme, as NAME-light.svg and NAME-dark.svg.

    Args:
        draw: Returns the chart, drawn in a theme's colours.
        name: The start of the files' names, in the working folder.
    """
    for theme, colors in THEMES.items():
        chart = (
            draw(colors)
            .configure(
                background="transparent",
                font="Roboto, Helvetica, Arial, sans-serif",
            )
            .configure_view(stroke=None)
            .configure_axis(
                labelColor=colors.muted,
                titleColor=colors.muted,
                gridColor=colors.grid,
                domainColor=colors.grid,
                tickColor=colors.grid,
                labelFontSize=12,
                titleFontSize=12,
                titleFontWeight="normal",
            )
            .configure_legend(
                labelColor=colors.text,
                labelFontSize=12,
                symbolType="square",
            )
        )
        chart.save(f"{name}-{theme}.svg")
