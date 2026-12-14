"""WCAG contrast of the colour tokens in app.css, in both themes. Fails if a palette change makes text hard to read."""
import re
from pathlib import Path

import pytest

CSS = (Path(__file__).parent.parent / "chi" / "web" / "static" / "app.css").read_text()


def tokens(block):
    return dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", block))


LIGHT = tokens(CSS[CSS.index(":root {"):CSS.index("@media (prefers-color-scheme: dark)")])
DARK = dict(LIGHT, **tokens(CSS[CSS.index("@media (prefers-color-scheme: dark)"):CSS.index("* { box-sizing")]))


def luminance(hex_colour):
    channels = [int(hex_colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def ratio(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# (foreground, background, minimum ratio)
PAIRS = [
    ("ink", "bg", 7), ("ink", "panel", 7), ("ink", "panel-2", 7), ("ink", "fill", 7), ("ink", "fill-strong", 7),
    ("muted", "bg", 4.5), ("muted", "panel", 4.5), ("muted", "panel-2", 4.5), ("muted", "fill", 4.5), ("muted", "fill-strong", 4.5),
    ("accent", "bg", 4.5), ("accent", "panel", 4.5), ("accent", "panel-2", 4.5), ("accent", "fill", 4.5),
    ("good", "good-bg", 4.5), ("warn", "warn-bg", 4.5), ("crit", "crit-bg", 4.5), ("ai", "ai-bg", 4.5),
    ("warn", "panel", 4.5), ("warn", "panel-2", 4.5), ("ai", "panel", 4.5), ("ai", "panel-2", 4.5),
    ("ink", "warn-bg", 7), ("ink", "info-bg", 7),
    ("bg", "ink", 7),                       # primary button label
    ("panel", "warn", 4.5), ("panel", "accent", 4.5),   # notice icon glyphs
    ("field-line", "panel", 3),             # input borders
    ("series-1", "panel-2", 3),             # chart line
    ("lo-ink", "lo1", 7), ("lo-ink", "lo2", 7), ("lo-ink", "lo3", 4.5),     # gap cells: international lower
    ("hi-ink", "hi1", 7), ("hi-ink", "hi2", 7), ("hi-ink", "hi3", 4.5),     # gap cells: international higher
    ("ink", "g0", 7),
]


@pytest.mark.parametrize("theme_name,theme", [("light", LIGHT), ("dark", DARK)])
@pytest.mark.parametrize("fg,bg,minimum", PAIRS)
def test_colour_pair_meets_contrast(theme_name, theme, fg, bg, minimum):
    got = ratio(theme[fg], theme[bg])
    assert got >= minimum, "%s: --%s on --%s is %.2f:1, needs %s:1" % (theme_name, fg, bg, got, minimum)
