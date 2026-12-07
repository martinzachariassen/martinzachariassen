# /// script
# requires-python = ">=3.9"
# dependencies = ["fonttools", "brotli"]
# ///
"""Render assets/banner-{light,dark}.svg: the animated mlz.no lockup.

GitHub shows an SVG in a README as an image, which runs no JavaScript and
loads no external fonts. So the animation is plain CSS inside the SVG, and
Plex Mono 700 is cut down to the letters of "mlz.no" and embedded. Colours
and the font come from https://mlz.no/brand/brand.json, the same tokens as
mlz.no.

One loop of the animation:

  1. the mark rises in and its M is traced, then cut out of the square
  2. a cursor blinks, then types "mlz", gliding one cell per letter
  3. the cursor shrinks into the period
  4. it grows back out of the period, types "no" and goes away, and the
     lockup holds
  5. the cursor comes back and backspaces it all, period too
  6. the M closes, the mark lifts away and the loop starts over

With reduced motion (or no animation support) the lockup sits still.

    uv run scripts/banner.py

or, without uv:

    python3 -m venv .venv && .venv/bin/pip install fonttools brotli
    .venv/bin/python scripts/banner.py
"""

import base64
import io
import json
import urllib.request
from pathlib import Path
from typing import NamedTuple

from fontTools import subset
from fontTools.ttLib import TTFont

BRAND_URL = "https://mlz.no/brand/brand.json"
OUT = Path(__file__).resolve().parent.parent / "assets"


# --- Text and sizes, in pixels -----------------------------------------------

WIDTH, HEIGHT = 1280, 240
TEXT = "mlz.no"
DOT = TEXT.index(".")  # the period's cell: the cursor turns into it
END = len(TEXT)  # the cell after the last letter, where the cursor rests
HEAD = range(DOT)  # "mlz", typed before the period
TAIL = range(DOT + 1, END)  # "no", typed after it

# Lockup proportions from BRAND.md: text 0.85× the mark, gap 0.4× the mark.
MARK = 112
FONT_SIZE = round(MARK * 0.85)
GAP = round(MARK * 0.4)
ADVANCE = FONT_SIZE * (0.6 - 0.03)  # one cell: Plex Mono is 600 units wide, tracked -0.03em

# The mark is drawn on a 32 × 32 grid, scaled up to MARK pixels. Its square
# is inset by one unit on every side.
GRID = MARK / 32
INSET = 1 * GRID
M_POINTS = "7,25 7,7 11.5,7 16,18.5 20.5,7 25,7 25,25"
LIFT = 10 / GRID  # how far the mark rises in and lifts away: 10px, in grid units


# --- Timeline, in seconds from the start of a loop ---------------------------

RISE_AT, RISE = 0.1, 0.9  # the mark rises in ("rise" on mlz.no)
TRACE_AT, TRACE = 0.45, 0.8  # the M is drawn ...
TRACE_GONE = TRACE_AT + TRACE + 0.25  # ... and its line fades away
CUT_AT, CUT = 0.95, 0.4  # the M is cut out while the line finishes

CURSOR_AT, BLINK = 0.9, 0.35  # the cursor fades in and blinks once
TYPED_HEAD = (1.7, 1.84, 2.03)  # each letter of "mlz"; the gaps are uneven, like a hand
CURSOR_BACK = TYPED_HEAD[0] - 0.2  # the cursor is back just before the first letter
GLIDE = 0.07  # the cursor slides to the next cell

SETTLE_AT, SETTLE = 2.4, 0.45  # the cursor shrinks into the period
SETTLED = SETTLE_AT + SETTLE
XFADE = 0.12  # cursor and period crossfade, short: the glyph is round, the cursor square
GROW = 0.35  # the cursor grows out of the period into a full cell

EMERGE_AT = SETTLED + 0.3  # a cursor grows out of the period into the next cell
EMERGED = EMERGE_AT + XFADE + GROW
TYPED_TAIL = (EMERGED + 0.2, EMERGED + 0.32)  # each letter of "no", uneven like "mlz"
FADE = 0.12  # a soft blink edge
REST_AT = TYPED_TAIL[-1] + 0.5  # the cursor goes away ...
HOLD = 1.5  # ... and the finished lockup holds without it

RETURN_AT = REST_AT + FADE + HOLD  # the cursor fades back in
DELETE_AT, DELETE_STEP = RETURN_AT + 0.3, 0.1  # and backspaces it all, period too, at key-repeat pace
CURSOR_OUT = DELETE_AT + END * DELETE_STEP + 0.05

CLOSE_AT, CLOSE = CURSOR_OUT + 0.1, 0.25  # the M closes ...
LEAVE_AT, LEAVE = CLOSE_AT + 0.15, 0.45  # ... and the mark lifts away
LOOP = round(LEAVE_AT + LEAVE + 0.7, 2)  # a beat of nothing before it starts over

EASE = "cubic-bezier(0.2, 0.7, 0.2, 1)"  # var(--ease) on mlz.no
EASE_IN = "cubic-bezier(0.7, 0, 0.84, 0)"  # for exits
PEN = "cubic-bezier(0.65, 0, 0.35, 1)"  # a pen stroke: starts and stops gently


def typed_at(cell):
    """When the letter in `cell` is typed."""
    return TYPED_HEAD[cell] if cell < DOT else TYPED_TAIL[cell - DOT - 1]


def deleted_at(cell):
    """When the character in `cell` is backspaced, from the end."""
    return DELETE_AT + (END - 1 - cell) * DELETE_STEP


# --- Font and layout ---------------------------------------------------------


class Ink(NamedTuple):
    """A glyph's ink box in pixels, x from the glyph origin, y up from the baseline."""

    left: float
    bottom: float
    right: float
    top: float


class Rect(NamedTuple):
    """A box in SVG pixels, y down."""

    x: float
    y: float
    width: float
    height: float


class Layout(NamedTuple):
    mark_x: float  # the mark's 32 × 32 grid, top left
    mark_y: float
    text_x: float  # the origin of the first cell
    baseline: float
    cursor: Rect  # in the first cell; x is relative to text_x


def fetch(url):
    with urllib.request.urlopen(url) as response:
        return response.read()


def load_font(url, text):
    """Cut the font down to `text`. Return it as a woff2 data URI, with the
    ink box of each character at FONT_SIZE."""
    # Keep the font's own timestamp, so rerunning the script changes nothing.
    font = TTFont(io.BytesIO(fetch(url)), recalcTimestamp=False)
    options = subset.Options()
    options.flavor = "woff2"
    subsetter = subset.Subsetter(options)
    subsetter.populate(text=text)
    subsetter.subset(font)

    scale = FONT_SIZE / font["head"].unitsPerEm
    cmap = font.getBestCmap()
    ink = {}
    for char in set(text):
        glyph = font["glyf"][cmap[ord(char)]]
        ink[char] = Ink(*(v * scale for v in (glyph.xMin, glyph.yMin, glyph.xMax, glyph.yMax)))

    buf = io.BytesIO()
    font.flavor = "woff2"
    font.save(buf)
    return "data:font/woff2;base64," + base64.b64encode(buf.getvalue()).decode(), ink


def layout(ink):
    """Centre what is actually drawn, from the left edge of the mark's square
    to the right edge of the last letter's ink, in the banner. The text
    stands GAP from the mark, and the ink from its ascender to its baseline
    is centred on the mark. The cursor is as tall as that ink and stands on
    the baseline, in the middle of the cell."""
    last = ink[TEXT[-1]]
    span = (MARK - INSET) + GAP + (END - 1) * ADVANCE + last.right
    mark_x = (WIDTH - span) / 2 - INSET
    mark_y = (HEIGHT - MARK) / 2

    tallest = max(box.top for box in ink.values())  # the ascender of the l
    baseline = HEIGHT / 2 + tallest / 2
    width = FONT_SIZE * 0.5
    centre = FONT_SIZE * 0.3  # the middle of a 600-unit cell
    cursor = Rect(centre - width / 2, baseline - tallest, width, tallest)
    return Layout(mark_x, mark_y, mark_x + MARK + GAP, baseline, cursor)


# --- CSS keyframes -----------------------------------------------------------
#
# Frames are (seconds, css) pairs. A frame holds its value until the next one,
# unless it is wrapped in ease() or fade(), which animate towards the next one.


def ease(css, curve=EASE):
    return f"{css}; animation-timing-function: {curve}"


def fade(t, start, end, duration=FADE, curve="ease-in-out"):
    """Opacity from `start` to `end`, over `duration` seconds from `t`."""
    return [(t, ease(f"opacity: {start}", curve)), (t + duration, f"opacity: {end}")]


def keyframes(name, frames):
    rules = []
    last = 0
    for t, css in frames:
        assert last <= t <= LOOP, f"{name}: frame at {t:.2f}s is out of order"
        last = t
        if "animation-timing-function" not in css:
            css += "; animation-timing-function: step-end"
        rules.append(f"  {t / LOOP * 100:.3f}% {{ {css}; }}")
    return f"@keyframes {name} {{\n" + "\n".join(rules) + "\n}"


def animations(ink, place):
    """The frames of every animation in the banner, by name."""
    # The mark.
    below = f"opacity: 0; transform: translateY({LIFT:.2f}px) scale(0.96)"
    above = f"opacity: 0; transform: translateY({-LIFT:.2f}px) scale(0.96)"
    rest = "opacity: 1; transform: translateY(0) scale(1)"
    mark = [
        (0, below),
        (RISE_AT, ease(below)),
        (RISE_AT + RISE, rest),
        (LEAVE_AT, ease(rest, EASE_IN)),
        (LEAVE_AT + LEAVE, above),
        (LOOP, above),
    ]

    # The M: a line is traced around it, then the shape is cut out.
    trace = [
        (0, "opacity: 0; stroke-dashoffset: 100"),
        (TRACE_AT, ease("opacity: 1; stroke-dashoffset: 100", PEN)),
        (TRACE_AT + TRACE, ease("opacity: 1; stroke-dashoffset: 0", "ease-out")),
        (TRACE_GONE, "opacity: 0; stroke-dashoffset: 0"),
        (LOOP, "opacity: 0; stroke-dashoffset: 0"),
    ]
    cut = [
        (0, "opacity: 0"),
        *fade(CUT_AT, 0, 1, CUT, "ease-out"),
        *fade(CLOSE_AT, 1, 0, CLOSE, EASE),
        (LOOP, "opacity: 0"),
    ]

    # Each letter shows from the moment it is typed until it is backspaced.
    letters = {
        f"ch{cell}": [
            (0, "opacity: 0"),
            (typed_at(cell), "opacity: 1"),
            (deleted_at(cell), "opacity: 0"),
            (LOOP, "opacity: 0"),
        ]
        for cell in [*HEAD, *TAIL]
    }

    # The cursor moves from cell to cell, and squeezes into the period's ink.
    def at(cell):
        return f"transform: translate({cell * ADVANCE:.2f}px, 0) scale(1, 1)"

    def glide(t, src, dst):
        return [(t, ease(at(src))), (t + GLIDE, at(dst))]

    def type_word(cells):
        # Each letter appears under the cursor as it glides off it.
        return [frame for cell in cells for frame in glide(typed_at(cell), cell, cell + 1)]

    def backspace(cells):
        # Each character goes as the cursor glides back over it.
        return [frame for cell in reversed(cells) for frame in glide(deleted_at(cell), cell + 1, cell)]

    dot, cursor = ink["."], place.cursor
    on_dot = (
        f"transform: translate({DOT * ADVANCE + dot.left - cursor.x:.2f}px, "
        f"{place.baseline - dot.top - cursor.y:.2f}px) "
        f"scale({(dot.right - dot.left) / cursor.width:.4f}, {(dot.top - dot.bottom) / cursor.height:.4f})"
    )
    cursor_move = [
        (0, at(0)),
        *type_word(HEAD),
        (SETTLE_AT, ease(at(DOT))),
        (SETTLED, on_dot),
        (EMERGE_AT + XFADE, ease(on_dot)),
        (EMERGED, at(DOT + 1)),
        *type_word(TAIL),
        *backspace(range(END)),
        (LOOP, at(0)),
    ]

    # The period appears as the cursor shrinks into it, and stays while a new
    # cursor grows out of it and types "no". On the way out it is backspaced
    # like the letters.
    cursor_blink = [
        (0, "opacity: 0"),
        *fade(CURSOR_AT, 0, 1),
        *fade(CURSOR_AT + BLINK, 1, 0),
        *fade(CURSOR_BACK, 0, 1),
        *fade(SETTLED - XFADE, 1, 0, XFADE, "linear"),
        *fade(EMERGE_AT, 0, 1, XFADE, "linear"),
        *fade(REST_AT, 1, 0),
        *fade(RETURN_AT, 0, 1),
        *fade(CURSOR_OUT, 1, 0),
        (LOOP, "opacity: 0"),
    ]
    period = [
        (0, "opacity: 0"),
        *fade(SETTLED - XFADE, 0, 1, XFADE, "linear"),
        (deleted_at(DOT), "opacity: 0"),
        (LOOP, "opacity: 0"),
    ]

    return {
        "mark": mark,
        "cut": cut,
        "trace": trace,
        "period": period,
        "cursor-move": cursor_move,
        "cursor-blink": cursor_blink,
        **letters,
    }


# --- SVG ---------------------------------------------------------------------


def svg(colors, font, ink):
    """The banner in one theme's `colors`."""
    place = layout(ink)
    loop = f"{LOOP}s infinite"
    css = "\n".join(keyframes(name, frames) for name, frames in animations(ink, place).items())

    word = "".join(
        f'<text class="{"period" if char == "." else f"ch{cell}"}" '
        f'x="{place.text_x + cell * ADVANCE:.2f}" y="{place.baseline:.2f}">{char}</text>'
        for cell, char in enumerate(TEXT)
    )
    letters = "\n".join(f".ch{cell} {{ animation: ch{cell} {loop}; }}" for cell in [*HEAD, *TAIL])
    cursor = place.cursor

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" width="{WIDTH}" height="{HEIGHT}" role="img" aria-label="{TEXT}">
<style>
@font-face {{ font-family: "Plex"; font-weight: 700; src: url({font}) format("woff2"); }}
svg {{ shape-rendering: geometricPrecision; text-rendering: geometricPrecision; }}
text {{ font-family: "Plex", ui-monospace, Menlo, monospace; font-weight: 700; font-size: {FONT_SIZE}px; fill: {colors["fg"]}; }}
.period {{ fill: {colors["accent-deep"]}; }}
.trace {{ opacity: 0; fill: none; stroke: #000; stroke-width: 1.4; stroke-linejoin: round; stroke-linecap: round; stroke-dasharray: 100; }}
.cursor {{ opacity: 0; fill: {colors["accent-deep"]}; transform-box: fill-box; transform-origin: 0 0; }}

.mark {{ transform-box: fill-box; transform-origin: center; animation: mark {loop}; }}
.cut {{ animation: cut {loop}; }}
.trace {{ animation: trace {loop}; }}
.period {{ animation: period {loop}; }}
.cursor {{ animation: cursor-move {loop}, cursor-blink {loop}; }}
{letters}

{css}

@media (prefers-reduced-motion: reduce) {{
  * {{ animation: none !important; }}
}}
</style>
<defs>
  <!-- White keeps the square, black cuts it: the M and its tracing line. -->
  <mask id="m" maskUnits="userSpaceOnUse" x="0" y="0" width="32" height="32">
    <rect x="1" y="1" width="30" height="30" rx="6" fill="#fff"/>
    <polygon class="cut" points="{M_POINTS}" fill="#000"/>
    <polygon class="trace" points="{M_POINTS}" pathLength="100"/>
  </mask>
</defs>

<g transform="translate({place.mark_x:.2f} {place.mark_y:.2f}) scale({GRID})">
  <g class="mark">
    <rect x="1" y="1" width="30" height="30" rx="6" fill="{colors["fg"]}" mask="url(#m)"/>
  </g>
</g>

<g class="word">{word}</g>
<rect class="cursor" x="{place.text_x + cursor.x:.2f}" y="{cursor.y:.2f}" width="{cursor.width:.2f}" height="{cursor.height:.2f}"/>
</svg>
"""


def main():
    brand = json.loads(fetch(BRAND_URL))
    font, ink = load_font(brand["fonts"]["mono"]["files"][1], TEXT)
    OUT.mkdir(exist_ok=True)
    for theme in ("light", "dark"):
        path = OUT / f"banner-{theme}.svg"
        path.write_text(svg(brand["colors"][theme], font, ink))
        print(f"{path.relative_to(OUT.parent)}  {path.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
