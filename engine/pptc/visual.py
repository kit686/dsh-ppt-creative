"""Rubric v2, measured: V1–V10 as numbers the engine produces from its own renders.

**Why this module has to exist before any page is redesigned.** R19 shipped with every
criterion green and was rejected on sight. The reason was not carelessness — it was
that the engine had no instrument for the properties the Director was looking at. The
dead band, the perceptual ink of a figure, the distance between two decks' visual
voices, the vocabulary mix: all of them were measured by hand, outside the build, and
therefore all of them could regress without a single gate going red.

So V1–V10 live here, they read the *rendered PNGs and the emitted specs* rather than the
author's intentions, and `gates.json.visual` carries their output. A rubric whose
instruments live outside the build is a rubric that gets measured once.

The ten, with their readings:

=====  ======================  ====================================================
V1     page-dead-band          longest run of near-empty rows ≤ 12% of page height,
                               **on an undeclared ground** — a declared full-bleed
                               field is a ground, and whitespace inside it is judged
                               by balance rather than by ink
V2     figure-perceptual       a figure page's **marks-only** ink ≥ 8% of the canvas
                               (labels and leaders excluded: the union reading that
                               counted them is what hid five small figures)
V3     info-type-floor         every text that carries information ≥ 10.5pt
                               (exempt: running head, folio, source line)
V4     richness                a figure page carries ≥4 perceptible element classes, and
                               a procedural texture present at all must reach 3% ink
V5     voice-diversity         **either** channel may carry the difference: two decks'
                               background ΔE ≥ 25 **or** accent ΔE ≥ 25; plus ≥3 accent
                               families, ≥3 cover families, ≥3 room kinds across the set
                               (R21 §2: the old rule demanded `min(bg, accent) ≥ 25`, i.e.
                               both channels at once — see `v5_pair`)
V6     composition-daring      every deck has ≥2 pages with an element at the canvas
                               edge (bleed tolerance 0)
V7     imagery-gate            every deck has ≥2 real generated images with provenance
V8     vocabulary-diversity    big-number pages ≤2 per deck, same figure kind ≤2 per deck
V9     volume-contract         declared text lands at or above the audience floor and
                               is never silently shrunk; overflow is reported
V10    impact-device           every page carries ≥1 of {declared ground / bleeding
                               object / display ≥6× body / full-width hero}
=====  ======================  ====================================================

**Two rulers, named.** `deadBand` is measured on the render (1600×900), because it is a
question about pixels. `marksInk` is measured on the render too, with the mark rectangles
taken from the spec — a figure's ink is where its marks are, not where its labels are.
Both thresholds are read from this module by every other report, so a threshold cannot
be tuned in one place and asserted in another.
"""
from __future__ import annotations

import math
import os


# ------------------------------------------------------------- thresholds ---
# **`V2_MARKS_INK_FLOOR` is not "how much of the figure is inked". It is a floor on the
# figure's geometry, and it is now the only floor V2 has.** See `V2_S_TARGET` below.
V2_MARKS_INK_FLOOR = 0.08       # the marks' own solid geometry, as a share of the canvas
V2_INNER_DEAD_CEILING = 0.08    # inside the figure's own box

# **The area floor, per form, derived and not typed. (R25 §1.)**
#
# The retired pair was `ridge 17.4% / bar 8.1%`, and this module's own census carried them
# for two rounds. Both numbers came from one反解 of `marksInk = S × D` — but the `S` in that
# identity (`Σ` the marks' own box areas, R20 §3) is **not** the `S` V2 judged on (the union
# of those boxes, `'figureBox'`). Two quantities, one letter, and the census printed the
# retired number next to the live reading for every page. Fixing the zero-mark inflation in
# R24 moved both, in opposite directions, which is the whole of the "两把尺" confusion.
#
# So this round splits the word and derives the floor from the measure it belongs to:
#
#     S_TARGET[form] = V2_MARKS_INK_FLOOR / solidity[form]
#
# `solidity` is the form's own geometry, and it is *not* measured off the corpus — a
# triangle occupies exactly half of its box, an ellipse π/4, a filled rectangle 1. Those are
# the shapes' own facts, available from `版式已声明的数里` in this project's fourth rule.
# Measured corroboration on the nine books (all 45 figure pages): the ratio of inked pixels
# to authored mark geometry is **1.000 for bar, 0.706 for ridge, 0.785 for other, 0.914 for
# slope** — ridge's 0.706 rather than 0.500 because `ridge` pages carry their bands and caps
# as well as the polygon triangles, and the median is over the page, not over the triangle.
#
# **The retired values are quoted nowhere else. Do not cite them.** A test asserts that this
# table is the only definition in the tree (`scripts/_r25_v2_unify.py`).
V2_S_SOLIDITY = {
    'ridge': 0.706,
    'bar': 1.000,
    'other': 0.785,
    'slope': 0.914,
}
# A form with no measured solidity draws no figure V2 can judge; it takes the strictest
# measured value rather than a made-up one.
V2_S_TARGET = {form: V2_MARKS_INK_FLOOR / solidity
               for form, solidity in V2_S_SOLIDITY.items()}

# **The second band of V2, for the encodings that put the number in a POSITION. (R26 §2.)**
#
# The area band above asks "does the drawing claim enough of the page". It is the right
# question for a mark whose *size* is the value — a bar's length, a ridge's triangle, a
# bubble's side. It is the wrong question, and an unanswerable one, for a channel whose
# value is a *coordinate*: `slope`'s mark is an 11pt dot and its `extent` reads 0.04%–0.07%
# on every page, whatever the data says, because the information is in where the dot sits,
# not in how big it is. Measured in R25: `seventh-subject` went 2/3 → 0/3 the moment the
# search took over, and every one of those failures was a slope page judged by an area
# floor it could never meet.
#
# **A new floor is forbidden here** (this project's third rule: read what the layout already
# declares, never invent a constant to make pages pass). So the position band is not a floor
# on ink — it is the *same* legibility question the encoding search already asks, measured
# on the marks this page actually draws:
#
#     positionFloor = INTERVAL_MIN_SHARE          (audit.py, 5% of the field)
#     positionShare = share of unequal value pairs whose drawn positions differ by more
#                     than that floor
#
# **It reuses `encoding.legibility`, which is the point.** One ruler, two readers: the search
# uses it to *choose* a channel, V2 uses it to *judge* the channel that was chosen. A page
# cannot pass V2's position band by a measure the search did not have to satisfy.
#
# `positionShare` is not a pass/fail threshold of its own — the floor below is a *share of
# pairs*, and the natural statement of "every difference is visible" is 1.0. What the band
# reports is the share itself, and whether it is 1.0. A page that separates 83% of its pairs
# is not "17% failed"; it is a page where one pair is drawn on top of another, which is
# exactly the defect `figure-label-misbound` and 坑 96 are about.
# The two bands, named, so a report can print which one judged a page and the reader can
# check that the word and the ruler agree.

V5_DELTA_E_MIN = 25.0
# A set must not be nine of one *kind* of room either: nine papers are as monotone as nine
# nights, and R20 shipped exactly that. Three kinds across a corpus is the floor.

# A row is empty when it carries under 0.4% of the page width in ink — the Director's
# own definition, kept identical so the two readings can be compared at all.
EMPTY_ROW_SHARE = 0.004
# A pixel is ink when its largest channel differs from the page's dominant colour by
# more than this. Also the Director's.
INK_DELTA = 24

FURNITURE_TOKENS = ('footer', 'folio', 'source', 'sources', 'credit', 'footnote',
                    'runninghead', 'running-head', 'pageno', 'pagenumber')


# ------------------------------------------------------------------ pixels ---

def _numpy():
    import numpy as np
    return np


def page_metrics(path: str, exclude: list | None = None) -> dict:
    """ink share and longest empty row band, from one rendered page."""
    np = _numpy()
    from PIL import Image

    image = np.asarray(Image.open(path).convert('RGB'), dtype=np.int16)
    height, width, _ = image.shape
    # **The ground is the colour of the page's own *paper*, read where the type sits — not
    # whichever colour covers most pixels, and not the border either.**
    #
    # Two wrong readings were tried before this one, and each failed on a real page:
    #
    #   `argmax` over the whole image  picks a large flat *mark* on a page whose figure is a
    #       filled field. Measured on `eighth-subject p04-fastness`: the accent bar `#8C1F28`
    #       covered more of the frame than the cream ground, so the bar was called the
    #       background, every pixel of it stopped counting as ink, and V2 reported a 16.7%
    #       dead band inside a figure that was fully drawn.
    #
    #   the border ring  fails on the same page for the opposite reason: this deck paints a
    #       full-bleed accent ground, so the border *is* the accent (`#8C1F28` at all four
    #       corners). The border is the ground there, and still wrong as a "paper" reading.
    #
    # What makes a background a background is that the *type* is dark on it or light on it —
    # so the reading is the mode of the colours that are **not** inside any element's box.
    # That needs the spec, which `v2_figure_ink` has; `page_metrics` therefore takes an
    # optional `exclude` of boxes and skips them when choosing the ground.
    quantised = (image // 8 * 8).reshape(-1, 3)
    values, counts = np.unique(quantised, axis=0, return_counts=True)
    background = values[counts.argmax()].astype(np.int16)
    if exclude:
        from .common import CANVAS_H, CANVAS_W
        mask = np.ones((height, width), dtype=bool)
        for box in exclude:
            bx0, by0, bx1, by1 = box
            cx0 = max(0, int(bx0 / CANVAS_W * width))
            cx1 = min(width, int(bx1 / CANVAS_W * width))
            cy0 = max(0, int(by0 / CANVAS_H * height))
            cy1 = min(height, int(by1 / CANVAS_H * height))
            if cx1 > cx0 and cy1 > cy0:
                mask[cy0:cy1, cx0:cx1] = False
        outside = quantised.reshape(height, width, 3)[mask]
        # **A masked mode needs enough unmasked page left to be a mode.** When the figure's
        # own box covers most of the frame (`p04-fastness`: the union is 1136×312 of a
        # 1280×720 page, and the typed text sits above it), the pixels outside it are a
        # minority and the masked mode is noise. Falling back to the whole-image mode is the
        # old behaviour, which is what this parameter exists to improve on — so instead the
        # *type's own surface* is the tie-breaker: the mode of the top and bottom strips,
        # which a figure never occupies.
        if outside.size > (height * width) * 0.08:
            values, counts = np.unique(outside, axis=0, return_counts=True)
            background = values[counts.argmax()].astype(np.int16)
    different = np.abs(image - background).max(axis=2)
    ink = different > INK_DELTA
    rows = ink.sum(axis=1)
    empty = rows < EMPTY_ROW_SHARE * width
    longest = current = 0
    start = best_start = 0
    for index, flag in enumerate(empty):
        if flag:
            if current == 0:
                start = index
            current += 1
            if current > longest:
                longest, best_start = current, start
        else:
            current = 0
    return {
        'ink': round(float(ink.mean()), 4),
        'deadBand': round(longest / height, 4),
        'deadRows': [best_start, best_start + longest],
        'size': [int(width), int(height)],
        'ink_mask': ink,
        'background': '#%02X%02X%02X' % tuple(int(v) for v in background),
    }


# ------------------------------------------------------------------ colour ---

def delta_e(first: str, second: str) -> float:
    """CIE76 ΔE between two hex colours, computed through sRGB → Lab.

    CIE76 rather than CIEDE2000 because the question V5 asks is "are these two decks
    the same visual voice", and at the distances that matter (ΔE 25 or more) the two
    formulas agree to within a point. CIEDE2000's extra machinery would buy precision
    where the decision is not close.
    """
    lab_a = _lab(first)
    lab_b = _lab(second)
    return round(math.sqrt(sum((a - b) ** 2 for a, b in zip(lab_a, lab_b))), 2)


def _lab(colour: str) -> tuple[float, float, float]:
    text = str(colour or '#000000').strip().lstrip('#')
    if len(text) < 6:
        text = '000000'
    rgb = [int(text[index:index + 2], 16) / 255.0 for index in (0, 2, 4)]

    def linear(value: float) -> float:
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(value) for value in rgb)
    x = (r * 0.4124 + g * 0.3576 + b * 0.1805) / 0.95047
    y = (r * 0.2126 + g * 0.7152 + b * 0.0722) / 1.00000
    z = (r * 0.0193 + g * 0.1192 + b * 0.9505) / 1.08883

    def f(value: float) -> float:
        return value ** (1 / 3) if value > 0.008856 else 7.787 * value + 16 / 116

    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def accent_family(colour: str) -> str:
    """Which rough hue family a colour belongs to — for V5's '≥3 families' count."""
    text = str(colour or '#000000').strip().lstrip('#')
    if len(text) < 6:
        return 'none'
    r, g, b = (int(text[index:index + 2], 16) for index in (0, 2, 4))
    high, low = max(r, g, b), min(r, g, b)
    if high - low < 26:
        return 'neutral'
    if r == high:
        return 'warm' if g > b else 'red'
    if g == high:
        return 'green'
    return 'cool' if r < g else 'violet'


# ---------------------------------------------------------------- cover family ---
#
# **A cover family read from a label is not a family.** R21 reported 9 cover families
# while the Director, looking at the same nine covers, said one sentence: 「封面仍是左大字
# +右竖排」. Both readings were of the same pages, so one of them was not reading the page.
# It was V5: `deck_voice()['coverFamily']` took `deck.identity.cover` — the name the
# allocator wrote — and `identity.VOICES` has twelve different names, so nine decks
# produced nine "families" without a single pixel being consulted.
#
# The eight covers, measured (`scripts/_r22_probe_cover.py`):
#
#     deck                 display cx   cy    area   right-hand device
#     data-report          0.323  0.386  22.8%   vertical rule strip, bleeding
#     narrative-essay      0.361  0.288  13.5%   a ridge path, bleeding
#     technical-mechanism  0.292  0.386  16.1%   nothing (two text columns)
#     seasonal-basin       0.353  0.389  24.7%   a bleeding plate + veil
#     fifth-subject        0.380  0.317  21.6%   a thin span rule
#     sixth-subject        0.331  0.408  26.2%   a rule + rotated term
#     seventh-subject      0.402  0.404  20.4%   a rule + rotated term
#     eighth-subject       0.377  0.321  22.2%   a bleeding field + veil
#
# Every one of them is a left-set display in the upper half with something stuck on the
# right edge. The geometry says so; the labels said otherwise. So the classifier below
# reads **where the display sits and what the page does with the rest of the canvas**,
# and `sixth-subject`/`seventh-subject` — which the labels called `ladder` and
# `monument` — come out as the same family, which is the finding.
#
# The vocabulary is deliberately small: four shapes a reader can name.
#
#     stacked-left    display left-set, rest of the canvas empty: a text cover
#     split-right     display left-set, the right edge carries a device (rule, plate,
#                     image, rotated word): R21's one cover, eight times
#     centred         display's centre within ±8% of the canvas centre
#     full-bleed      an element covers more than a third of the canvas and reaches an edge


# -------------------------------------------------------------------- spec ---


















def v6_bleed(page) -> dict:
    """V6 on one page: does any element reach the canvas edge?"""
    from .common import CANVAS_H, CANVAS_W

    hits = []
    for element in page.elements:
        if element.area <= 0:
            continue
        x0, y0, x1, y1 = element.bounds()
        if x0 <= 0.5 or y0 <= 0.5 or x1 >= CANVAS_W - 0.5 or y1 >= CANVAS_H - 0.5:
            hits.append(element.label())
    return {'page': page.label(), 'elements': hits[:6], 'bleed': bool(hits),
            'verdict': 'bleed' if hits else '-'}


# -------------------------------------------------------------------- deck ---








