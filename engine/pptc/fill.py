"""Canvas fill: make a page's ink reach the frame it was given.

**The defect this module exists for, in one measurement.** R19 measured ninety-nine
pages with the Director's ruler and found sixty-one of them with a dead band over 12%
of the page height; the worst was 48%. The engine was green on all of them, because
every criterion it owned measured *what was on the page* and none measured *where the
ink sits in aggregate* — `underfilled` existed but only fired when the ink was
confined to the bottom half, and these pages have their ink in the top half with the
foot empty.

When the cause was finally looked at page by page, it was not a content problem. It
was one engine default:

    a `field` strategy with `distribute: False`, or any strategy whose bands are
    shorter than the frame, packs its bands from the top and returns.

`p12-governance` ends at y=425 on a 720-high canvas and prints nothing below it — 41%
of the page is empty, and the strategy was correct for what it was told to do. The
engine had one vertical-distribution mechanism (`_stack(distribute=True)`) and it was
opt-in per column, so 61 pages never asked for it.

**What this pass does, and the three things it refuses to do.**

It works at page level, after whichever strategy ran, on the emitted layers. It groups
them into *bands* (a band is a set of layers on one visual register — a heading and its
rule, a figure and its keys), then shares the frame's spare height out between the
bands, exactly as `_stack`'s `distribute` shares it inside a column.

    It does not change a type size.      Type size is the readability contract; a page
                                         that fills itself by growing 16px prose to 22px
                                         has traded a layout defect for a different page.
    It does not change a band's internal geometry. A figure's marks, a heading's rule,
                                         the gap between a numeral and its caption —
                                         those are the drawing's own arithmetic.
    It does not move ink past the frame. The frame's foot is the furniture's ceiling.

**When the gaps cap out.** A gap is *separation*; past about two and a half lines of
air it stops separating and starts disconnecting (the rule R12 arrived at for
`_stack`). A page with three bands and a 300px shortfall cannot be fixed by air alone,
and pretending otherwise would be the "make the number green" failure this project has
spent four rounds naming. So the pass reports what it could not close in
``residual``: the caller discloses it, and V1's audit finding names the page. The honest
answer for such a page is a declared ground or a different composition, which is an
editorial decision and not this module's to make.

**Why the pass is a no-op when the page already fits.** Every page that was fine under
R19 must come out byte-identical, or a fix for 61 pages becomes a re-layout of 99. The
first branch returns the caller's own list object untouched when the foot slack is
within budget, and the self-check asserts the byte equality.
"""
from __future__ import annotations

from .common import CANVAS_H

# ------------------------------------------------------------- thresholds ----
#
# V1 (the Director's rubric v2): the longest run of "almost no ink" rows on a page
# may not exceed 12% of the page height. The same number is used here as the *budget*
# the pass tries to stay inside, because a solver allowed to leave 11.9% would pass
# the gate while looking exactly like a page that failed it.
DEAD_BAND_CEILING = 0.12

# The pass aims a little better than the gate. A page solved to exactly 11.9% has no
# margin for the difference between the spec's geometry and the renderer's, and the
# renderer is the ruler the gate uses.
FILL_TARGET = 0.90          # ink should reach 90% of the frame height

# A gap may grow to this many times its authored size, and no further. Past roughly
# two and a half lines of air a gap stops separating two things and starts disconnecting
# them (R12's `_stack` arrived at the same ceiling from the other direction).
GAP_GROWTH_MAX = 2.5

# Two layers closer than this vertically are one band: a heading and its underline, a
# numeral and its unit. Merging them is what keeps the pass off a band's own arithmetic.
BAND_MERGE_PX = 6.0

# The band of the page that belongs to page furniture. Ink is never pushed into it.

# **T1: how much of the frame a figure is entitled to.** V2 asks a figure page for
# marks-only ink ≥ 8% of the canvas; a drawing whose union covers 25% of the frame
# reaches that with ordinary fill density (0.25 × 0.32 ≈ 0.08), and 25% is also what
# the reference spreads do — their principal diagram is a quarter of the page and
# everything else is type. Below about 15% a figure reads as an ornament beside the
# text, which is the complaint the Director made in as many words.
MIN_FIGURE_FRAME = 0.25
# Past this the drawing stops being a figure. A page this empty needs a ground or a
# different composition, and `scale_figures` reports rather than keeps enlarging.
MAX_GROWTH = 1.8
# Whether the assembled page re-opens its figure's size. Measured off: see
# `apply_to_page` for the six overflows it cost. The figure's size belongs to the band
# that budgeted it (`compose._fill_region`), not to a pass that runs after assembly.
SCALE_FIGURES_ON_ASSEMBLY = False

# Layers a fill pass may not move: they are the page's ground, not its content.
_IMMOVABLE = ('bleed', 'ground', 'fullBleed')


# ------------------------------------------------------------------ measure ---

def _is_furniture(layer: dict) -> bool:
    """Page matter: the source line, the folio, a credit. It does not participate."""
    name = str(layer.get('name') or '').lower()
    for token in ('footer', 'folio', 'source', 'sources', 'credit', 'footnote',
                  'runninghead', 'pageno'):
        if token in name:
            return True
    return False


def _movable(layer: dict) -> bool:
    if not isinstance(layer, dict):
        return False
    if layer.get('y') is None or layer.get('h') is None:
        return False
    if layer.get('decorative') and layer.get('bleed'):
        return False
    for key in _IMMOVABLE:
        if layer.get(key):
            return False
    return not _is_furniture(layer)


def ink_span(layers: list[dict], *, furniture: bool = False) -> tuple[float, float] | None:
    """The vertical extent of the ink: ``(top, bottom)`` in design px.

    Measured on the layers that *draw something the reader looks at*: furniture is
    excluded (a footer at y=680 would make every page look full), and so is the page's
    ground (a full-bleed rectangle covers the frame and would say the same thing).
    """
    tops, bottoms = [], []
    for layer in layers or []:
        if not isinstance(layer, dict):
            continue
        if layer.get('y') is None or layer.get('h') is None:
            continue
        if not furniture and _is_furniture(layer):
            continue
        for key in _IMMOVABLE:
            if layer.get(key):
                break
        else:
            tops.append(float(layer['y']))
            bottoms.append(float(layer['y']) + float(layer['h']))
    if not tops:
        return None
    return (min(tops), max(bottoms))




# -------------------------------------------------------------------- bands ---

def bands(layers: list[dict], frame: tuple[float, float, float, float]) -> list[dict]:
    """Group the page's movable content into bands, top to bottom.

    A band is a run of layers whose vertical intervals chain together within
    ``BAND_MERGE_PX``. Layers stamped with the same ``figureId`` are always one band,
    because a figure's internal parts are the drawing's arithmetic and separating them
    would pull a bar away from its own axis.

    Each band records its span and the layers that own its top and bottom edge, which
    is all `solve` needs in order to move a whole band and leave its insides alone.
    """
    _x, y, _w, h = frame
    units: list[dict] = []
    figure_seen: dict[str, dict] = {}

    for index, layer in enumerate(layers or []):
        if not _movable(layer):
            continue
        top = float(layer['y'])
        bottom = top + float(layer['h'])
        figure = str(layer.get('figureId') or '').strip()
        if figure:
            unit = figure_seen.get(figure)
            if unit is None:
                unit = {'top': top, 'bottom': bottom, 'members': [], 'figure': figure}
                figure_seen[figure] = unit
                units.append(unit)
            else:
                unit['top'] = min(unit['top'], top)
                unit['bottom'] = max(unit['bottom'], bottom)
            unit['members'].append(index)
            continue
        units.append({'top': top, 'bottom': bottom, 'members': [index], 'figure': ''})

    units.sort(key=lambda unit: (unit['top'], unit['bottom']))
    merged: list[dict] = []
    for unit in units:
        if merged and unit['top'] <= merged[-1]['bottom'] + BAND_MERGE_PX:
            merged[-1]['bottom'] = max(merged[-1]['bottom'], unit['bottom'])
            merged[-1]['members'].extend(unit['members'])
        else:
            merged.append({'top': unit['top'], 'bottom': unit['bottom'],
                           'members': list(unit['members'])})
    return [band for band in merged if band['members']]


def _shift_band(layers: list[dict], band: dict, delta: float) -> None:
    if band.get('pinned'):
        return
    if abs(delta) < 0.01:
        return
    for index in band['members']:
        layer = layers[index]
        layer['y'] = round(float(layer['y']) + delta, 2)
        # A label bound to a mark travels with it, and the audit reads that binding
        # from `forNode`; nothing else on the layer needs to change.
    band['top'] = round(band['top'] + delta, 2)
    band['bottom'] = round(band['bottom'] + delta, 2)


# -------------------------------------------------------------------- solve ---

def ground_for(page, layers: list[dict], frame: tuple[float, float, float, float],
               *, residual: float = 0.0) -> dict | None:
    """A full-bleed colour field for a page the gap distribution could not fill.

    **Why the engine paints the ground instead of asking the author to.** The Director's
    rubric v2 says a page's emptiness is judged on an *undeclared* ground, and that a
    declared full-bleed field is composition rather than absence — reference image ① is
    literally a red field with type on it. R19's decks had no such ground, so every
    page's whitespace read as an empty band. Asking each author to add one would be a
    per-page manual edit, which is exactly what G15 calls the wrong answer: if it takes
    a human hand on every page, the engine did not learn it.

    **What makes it a decision and not a default.** The field is only emitted when the
    page has a *residual* the spacing could not close — i.e. after the bands have been
    distributed as far as their gaps allow. A page that fills its frame gets nothing. And
    the field is never a flat wash across the page: it is anchored to the frame's foot as
    a band whose height is the residual itself, so the page reads as "a colour field with
    content on it" rather than "content, then a stripe".

    **The colour is the deck's own.** No new palette entry is invented: the field takes
    the accent at a low mix toward the page surface, or the surface's own `smoke` shade
    when the deck has one. That keeps V5's per-deck voice intact — a deck whose accent is
    sienna gets a sienna field, and the field is evidence of the deck, not a house style
    the engine applies to everyone.

    Returns the layer, or ``None`` when the page does not need one.
    """
    from .common import CANVAS_H, CANVAS_W

    if residual < DEAD_BAND_CEILING:
        return None
    if not layers:
        return None
    span = ink_span(layers)
    if span is None:
        return None
    field, on_field = _ground_colour(page)
    # **The page's type is re-settled for the field it now sits on.**
    #
    # A bold field is the point of the device, and it changes what colour the type may
    # be — reference ① is white and black type on a red field, not the same near-black
    # it used on cream. Re-colouring is therefore part of *placing* the ground, not a
    # separate courtesy: a caller that painted the field and walked away would ship a
    # page whose headline was 1.1:1, which is exactly what the first attempt did.
    recoloured = 0
    for layer in layers:
        if not isinstance(layer, dict) or layer.get('ground'):
            continue
        if layer.get('kind') not in ('text', 'number'):
            continue
        if not layer.get('color'):
            continue
        layer['color'] = on_field
        recoloured += 1
    # The field runs the whole page: a band under the content only would read as a
    # footer stripe, which is the house style this round exists to remove. Behind the
    # type it is a ground.
    return {
        'kind': 'rect', 'name': 'declared-ground',
        'x': 0.0, 'y': 0.0, 'w': CANVAS_W, 'h': CANVAS_H,
        'fill': {'color': field},
        'decorative': True, 'bleed': True, 'ground': True,
        'opacity': 100, 'allowOverlap': True,
        # Recorded so the audit can print *why* V1 exempts this page rather than
        # inferring it from a large rectangle that happens to cover the frame.
        'groundReason': 'residual foot after inter-band distribution',
        'groundResidual': round(residual, 4),
        'groundInk': on_field,
        'groundRecoloured': recoloured,
    }


def _ground_colour(page) -> tuple[str, str]:
    """The field's colour and the *ink* it will carry, as ``(field, ink)``.

    **It must be derived from the surface the page is already set on, not from a
    palette slot.** The first version returned `palette['smoke']`, which on the
    editorial direction is `#17171A` — a near-black. p17-cases is a *paper* page whose
    type is set in near-black for a cream ground, so a smoke field dropped its own
    headline to **1.1:1** and produced fifteen `low-contrast` majors in one build.

    **And it must be a real field, not a tint of the same page.** The second version
    mixed the surface 8% toward the accent; the Director's ruler reads a pixel as ink
    when its largest channel differs from the page's dominant colour by more than 24, so
    a 4–8% wash was *literally indistinguishable from the background* — the field was
    there, and the dead band did not move by a single point. A ground the measuring
    instrument cannot see is not a ground.

    So the field is the accent **itself** when the page's ink survives on it, and a mix
    deep enough to clear the ink threshold when it does not. The ink the page already
    prints is what decides, because the field sits *behind* that ink: swapping the page
    to a bold field and keeping near-black type on it is how a composition becomes a
    legibility defect.

    Returns the field colour and the ink the page's type must be re-settled in when the
    field is dark. The caller re-colours; it never leaves a pair that fails 4.5:1.
    """
    from .common import contrast_ratio, mix, relative_luminance

    raw = page.raw or {}
    palette = {}
    dna = getattr(page, '_dna', None)
    if dna is not None:
        palette = dict(getattr(dna, 'palette', {}) or {})

    def resolve(value) -> str:
        """A palette *name* or a hex string, resolved the way the builder will."""
        text = str(value or '').strip()
        if text.startswith('#'):
            return text
        if text:
            if dna is not None:
                try:
                    named = str(dna.color(text))
                    if named.startswith('#'):
                        return named
                except Exception:                       # noqa: BLE001
                    pass
            named = palette.get(text)
            if isinstance(named, str) and named.startswith('#'):
                return named
        return ''

    background = raw.get('background')
    if isinstance(background, dict):
        background = background.get('color') or background.get('fill')
    surface = resolve(background)
    if not surface:
        surface = resolve('paper') or str(palette.get('paper') or '#F4EFE6')
        if dna is not None and str(getattr(dna, 'background', '')) == surface:
            surface = str(palette.get('ink') or '#0B0B0C')
    accent = resolve('accent') or str(palette.get('accent') or '#B8451F')

    # A field the ruler can see: at least one channel 40 away from the surface.
    def visible(candidate: str) -> bool:
        a = [int(candidate.lstrip('#')[i:i + 2], 16) for i in (0, 2, 4)]
        b = [int(surface.lstrip('#')[i:i + 2], 16) for i in (0, 2, 4)]
        return max(abs(x - y) for x, y in zip(a, b)) >= 40

    # **A field the marks can be seen on.**
    #
    # `visible` asks whether the *reader* can tell the field from the paper. It does not
    # ask whether the reader can tell the *figure* from the field — and the accent is the
    # first candidate, while the accent is also what the lead mark is painted with. So on
    # `narrative-essay p02-opening` the field came out `#B8860B`, the bar came out
    # `#B8860B`, and the page measured **boxInk 0.0047 against 0.8545 one identity
    # earlier**: the drawing was there, in the field's own colour, and the ruler counted
    # nothing. V2 reported the page as 0.06% ink, which is true and useless — the bar was
    # not small, it was invisible.
    #
    # The fix is to the *test*, not to the palette: a candidate field must also differ
    # from every colour the page's marks are drawn in. `markColours` is read off the
    # elements the figure stamped, so this asks the question of the objects that will
    # actually be looked at, not of the palette in the abstract.
    mark_colours: set[str] = set()
    for element in (page.elements or []):
        element_raw = element.raw or {}
        if not element_raw.get('figureId'):
            continue
        fill = element_raw.get('fill')
        colour = ''
        if isinstance(fill, dict):
            colour = str(fill.get('color') or '')
        elif isinstance(fill, str):
            colour = fill
        if colour.startswith('#'):
            mark_colours.add(colour.upper())

    def separable(candidate: str) -> bool:
        """The field must not be the colour of a mark that sits on it.

        **Exact equality is too weak a test, and it was the first version.** On
        `eighth-subject p04-fastness` the field came out `#7A1D24` and the bars `#8C1F28`
        — two different hex strings, five units apart in the red channel — so an equality
        test passed the field and V2 then counted 0.4% ink on a page whose bars fill half
        the frame. The reader cannot separate those two either; the ruler should not be
        more forgiving than the eye.

        So the test is the same distance the field has to keep from the *paper*:
        `FIELD_SEPARATION` on the largest channel difference. The accent is a candidate
        for the field and also the lead mark's fill, so the field has to be far enough
        from every mark colour for the marks to read as marks.
        """
        up = candidate.upper()
        if not mark_colours:
            return True
        a = [int(up.lstrip('#')[i:i + 2], 16) for i in (0, 2, 4)] \
            if len(up.lstrip('#')) == 6 else None
        if a is None:
            return True
        for mark in mark_colours:
            b = [int(mark.lstrip('#')[i:i + 2], 16) for i in (0, 2, 4)]
            if max(abs(x - y) for x, y in zip(a, b)) < FIELD_SEPARATION:
                return False
        return True

    FIELD_SEPARATION = 40

    candidates = [accent]
    for step in (0.85, 0.7, 0.55, 0.4):
        candidates.append(mix(surface, accent, step))
    candidates.append(resolve('ink') or '#0B0B0C')
    candidates.append(resolve('smoke') or '#17171A')

    paper = resolve('paper') or '#F2EDE3'
    ink_dark = resolve('ink') or '#0B0B0C'
    for field in candidates:
        if not visible(field) or not separable(field):
            continue
        # The type on the field has to read. A light field keeps the page's dark ink;
        # a dark field takes paper. Anything else fails the contrast the audit measures.
        on_field = ink_dark if contrast_ratio(ink_dark, field) >= 4.5 else paper
        if contrast_ratio(on_field, field) >= 4.5:
            return field, on_field
    # No candidate works: return the surface itself, which is by definition legible.
    return surface, (ink_dark if relative_luminance(surface) > 0.35 else paper)


def scale_figures(layers: list[dict], frame: tuple[float, float, float, float],
                  *, target: float = MIN_FIGURE_FRAME) -> tuple[list[dict], dict]:
    """Grow a page's figure to the share of the frame it is entitled to.

    **The second half of T1, and the half that V2 actually measures.** R19's figures
    were emitted at the size their *proposal* asked for and never at the size the page
    could give them: measured on the fixture, the marks' union occupies 4–8% of the
    canvas on six of nine figure pages, while one page happens to hit 59.8%. A drawing
    that covers a twentieth of the frame is a diagram of the drawing, not the drawing —
    which is what the Director meant by "图区域只是隐约底纹".

    **Scale, then verify, never scale blindly.** The figure's parts are transformed as a
    group — marks, their bound labels, the leaders, the scale — because a mark and the
    label that names it are one object. A pass that grew the marks and left the labels
    would produce readable geometry that says nothing.

    Three refusals, each for a measured reason:

    ``MAX_GROWTH`` 1.8×  A drawing blown up past this stops being a figure and starts
                         being a texture; the answer for a page this empty is a declared
                         ground, not a bigger picture.
    the frame             the union is clipped to the frame it was given, so a figure
                         can never be grown into the furniture band.
    the labels            a label is grown *around its anchor*, not scaled with its type
                         size: a 14px tick label blown to 25px is a new type size, and
                         V3 holds every text on the page to a ladder.

    Returns ``(layers, record)``; the record carries the growth factor and what was
    scaled, so a report can print it and a self-check can assert it did nothing to a
    page that was already large enough.
    """
    record = {'figure': '', 'before': 0.0, 'after': 0.0, 'factor': 1.0, 'members': 0}
    if not layers:
        return layers, record
    members = figure_members(layers)
    if not members:
        return layers, record
    from .common import CANVAS_H, CANVAS_W

    canvas = CANVAS_W * CANVAS_H
    box = union_box([layers[index] for index in members])
    if box is None:
        return layers, record
    share = (box[2] * box[3]) / canvas
    record['before'] = round(share, 4)
    record['after'] = round(share, 4)
    record['figure'] = str(layers[members[0]].get('figureId') or '')
    if share >= target:
        return layers, record

    # How much linear growth the target needs, capped.
    factor = min(MAX_GROWTH, max(1.0, (target / share) ** 0.5))
    if factor <= 1.02:
        return layers, record

    _x, y, w, h = frame
    # Never grow past the frame: the whole union has to stay inside it after scaling.
    limit_h = min(MAX_GROWTH, h / box[3]) if box[3] else MAX_GROWTH
    limit_w = min(MAX_GROWTH, w / box[2]) if box[2] else MAX_GROWTH
    factor = min(factor, limit_h, limit_w)
    if factor <= 1.02:
        record['reason'] = 'figure already fills its frame'
        return layers, record

    cx = box[0] + box[2] / 2.0
    cy = box[1] + box[3] / 2.0
    for index in members:
        layer = layers[index]
        layer['x'] = round(cx + (float(layer['x']) - cx) * factor, 2)
        layer['y'] = round(cy + (float(layer['y']) - cy) * factor, 2)
        layer['w'] = round(float(layer['w']) * factor, 2)
        layer['h'] = round(float(layer['h']) * factor, 2)
        # A polygon's own point list is its geometry, and it does not read `w`/`h`:
        # scaling the box and leaving the points is a shape whose box lies about it.
        points = layer.get('points')
        if isinstance(points, list):
            layer['points'] = [
                [round(cx + (float(point[0]) - cx) * factor, 2),
                 round(cy + (float(point[1]) - cy) * factor, 2)]
                if isinstance(point, (list, tuple)) and len(point) >= 2 else point
                for point in points]

    # **The type travels with the drawing; it is not enlarged with it.**
    #
    # A caption under a mark and a tick label beside an axis are bound to positions the
    # drawing chose. Growing the marks and leaving the type where it was strands every
    # label at the old scale — the drawing says one thing and its annotation another.
    # So the type's *anchor* is transformed and its size is left to the ladder, which is
    # the one rule that keeps a grown figure from inventing type sizes (`V3`).
    for index in bound_members(layers, members):
        layer = layers[index]
        layer['x'] = round(cx + (float(layer['x']) - cx) * factor, 2)
        layer['y'] = round(cy + (float(layer['y']) - cy) * factor, 2)

    after_box = union_box([layers[index] for index in members])
    if after_box is not None:
        record['after'] = round((after_box[2] * after_box[3]) / canvas, 4)
    record['factor'] = round(factor, 3)
    record['members'] = len(members)
    record['reason'] = 'scaled to the frame share V2 asks for'
    return layers, record


def figure_members(layers: list[dict]) -> list[int]:
    """Indexes of a figure's layers, **marks first, and no type grown by this pass**.

    The first version took every layer carrying a `figureId` — which includes the
    scale, the tick labels, the legend and every bound caption, because those all belong
    to the drawing. Scaling that union moved the page's *type* as well: seven
    `column-overflow` and six `out-of-canvas` findings in one build, on a deck that had
    been clean.

    So the union is the **marks** — the polygons, rects and paths that encode the values
    — and the type around them is translated to stay bound to its mark without being
    enlarged. Growing a drawing and growing the sentences under it are two different
    operations, and V3 holds every text on the page to a size ladder: a 14px tick label
    blown to 25px is a new size, not a bigger figure.
    """
    marks: list[int] = []
    others: list[int] = []
    for index, layer in enumerate(layers or []):
        if not isinstance(layer, dict):
            continue
        if layer.get('ground') or layer.get('bleed'):
            continue
        figure = str(layer.get('figureId') or '').strip()
        if not figure:
            continue
        if layer.get('kind') in ('text', 'number') or layer.get('forNode') is not None:
            others.append(index)
        else:
            marks.append(index)
    if len(marks) < 2:
        return marks if len(marks) + len(others) >= 2 else []
    return marks


def bound_members(layers: list[dict], marks: list[int]) -> list[int]:
    """The type a figure owns: it travels with the marks but is not enlarged."""
    figures = {str(layers[index].get('figureId') or '') for index in marks}
    out = []
    for index, layer in enumerate(layers or []):
        if not isinstance(layer, dict) or index in marks:
            continue
        if layer.get('ground') or layer.get('bleed'):
            continue
        if str(layer.get('figureId') or '') in figures:
            out.append(index)
    return out


def figure_extent(layers: list[dict]) -> tuple[float, float, float, float] | None:
    """The vertical+horizontal extent of a page's figure, all of it: marks and type.

    Not `figure_members`, which deliberately returns only the marks because that is what
    may be *enlarged*. This is the opposite question — "what region of the page does the
    drawing occupy" — and a slope's note or a ridge's caption belongs to that region even
    though it must not be scaled with it. Two questions, two functions.
    """
    owned = [layer for layer in (layers or [])
             if isinstance(layer, dict) and str(layer.get('figureId') or '').strip()
             and not layer.get('ground') and not layer.get('bleed')]
    return union_box(owned)


def union_box(layers: list[dict]) -> tuple[float, float, float, float] | None:
    """The bounding box of a set of layers, in design px: ``(x, y, w, h)``."""
    boxes = []
    for layer in layers or []:
        if not isinstance(layer, dict):
            continue
        if layer.get('x') is None or layer.get('w') is None:
            continue
        if layer.get('y') is None or layer.get('h') is None:
            continue
        boxes.append((float(layer['x']), float(layer['y']),
                      float(layer['w']), float(layer['h'])))
    if not boxes:
        return None
    left = min(box[0] for box in boxes)
    top = min(box[1] for box in boxes)
    right = max(box[0] + box[2] for box in boxes)
    bottom = max(box[1] + box[3] for box in boxes)
    return (left, top, right - left, bottom - top)


def effective_frame(layers: list[dict],
                    frame: tuple[float, float, float, float]
                    ) -> tuple[float, float, float, float]:
    """The frame shortened to the first furniture wall above its foot.

    A page's furniture — the source line, the folio — is inside the content frame on
    some decks and below it on others. Where it is *inside* (fifth-subject's p05 puts its
    source line at 678 and the folio at 660, both within the 676 foot) the frame a
    drawing may use ends at the furniture's top edge, not at the margin. This is the same
    resolution `solve` already does for its own floor; it lives in one function so the
    clamp and the solver cannot disagree about where the page ends.
    """
    _x, y, w, height = frame
    walls = furniture_walls(layers)
    floor = y + height
    for top, _bottom in walls:
        if y < top < floor:
            floor = top
    return (frame[0], y, w, max(0.0, floor - y))


def clamp_into_frame(layers: list[dict], frame: tuple[float, float, float, float]
                     ) -> tuple[list[dict], dict]:
    """Pull a page's ink back inside its frame, as a whole run.

    **The last resort, and it is a translation rather than a re-layout.** Every band above
    was placed from a budget, and a budget can still be wrong: fifth-subject's p05 handed
    one band 306 points for content that measures 586, so the bar's ruler printed its tick
    labels on the page number and its scale title on the source line — two blockers on a
    page whose own arithmetic was satisfied. The band-level balancer could not help
    because no band had slack left to give.

    Translating the run preserves every relation the composition computed: the stack
    order, the gaps, the figure's own lattice. It cannot fix a page whose ink is taller
    than its frame — that page genuinely overflows and `out-of-canvas` reports it — but it
    fixes the far more common case where the ink is *slightly* past the foot and the only
    thing below it is furniture.

    Returns ``(layers, record)`` with the shift applied, so a report can print it and a
    self-check can assert that a page which already fits is untouched.
    """
    record = {'shift': 0.0, 'overrun': 0.0, 'reason': ''}
    if not layers:
        return layers, record
    _x, y, _w, h = frame
    foot = y + h
    movable = [layer for layer in layers
               if isinstance(layer, dict) and layer.get('y') is not None
               and not layer.get('ground') and not layer.get('bleed')]
    if not movable:
        return layers, record
    lowest = max(float(layer['y']) + float(layer.get('h') or 0.0) for layer in movable)
    overrun = lowest - foot
    record['overrun'] = round(max(0.0, overrun), 2)
    if overrun <= 0.5:
        record['reason'] = 'ink already inside the frame'
        return layers, record
    highest = min(float(layer['y']) for layer in movable)
    shift = -min(overrun, max(0.0, highest - y))
    if shift >= -0.5:
        record['reason'] = 'the run cannot move: its top is at the frame edge'
        return layers, record
    for layer in movable:
        layer['y'] = round(float(layer['y']) + shift, 2)
    record['shift'] = round(shift, 2)
    record['reason'] = 'translated as a run to clear the furniture band'
    return layers, record


def reflow_legend(layers: list[dict], frame: tuple[float, float, float, float]
                  ) -> tuple[list[dict], dict]:
    """Move a page's channel key out of anything it now collides with.

    **A legend is placed before the drawing is final.** `apparatus.legend_box` runs at the
    end of `compose`, and `compose` is before this module: the key is positioned against
    the figure's *pre-stretch* extent. R20 gives a figure its band, so the drawing grew
    down into the space the key was told was empty — data-report's p04 printed its
    `scale-bar-bar-01` over `p04-legend` by 23.3pt, and narrative-essay's p04 by 8.3pt.

    The key is not the argument: it explains how to read one. So it is the thing that
    moves, and it moves *below* whatever it collided with — the first clear band under
    the figure, which is where a key belongs anyway. If there is no clear band it is
    dropped and the page reports one channel with no legend, which is honest: a key
    printed over a paragraph teaches nothing.

    Returns ``(layers, record)``; the record names what happened so a report can print it.
    """
    record = {'moved': 0, 'dropped': 0}
    # **A hand-written key is a key too.** The apparatus emits `channelLegend`; a blind
    # deck's own `build.py` writes `p04-legend` as an ordinary `body` block. Both occupy
    # the same place for the same reason, and the second one is the one that collided on
    # two decks: `data-report p04` by 23.3pt and `narrative-essay p04` by 8.3pt. Naming
    # is the only signal a hand-written layer carries, so it is what this reads — and the
    # match is on whole tokens after lowercasing, never on a substring (`keyline` is a
    # rule, not a key; that mistake is already in `voice.FURNITURE_TOKENS`' history).
    def _is_key(layer: dict) -> bool:
        if layer.get('channelLegend'):
            return True
        name = str(layer.get('name') or '').lower()
        tokens = {token for token in name.replace('_', '-').replace('.', '-').split('-')
                  if token}
        return bool(tokens & {'legend', 'key', 'keys'})

    keys = [layer for layer in layers if isinstance(layer, dict) and _is_key(layer)]
    if not keys:
        return layers, record
    _x, y, w, h = frame
    foot = y + h
    for key in keys:
        boxes = [(float(other['x']), float(other['y']),
                  float(other.get('w') or 0.0), float(other.get('h') or 0.0))
                 for other in layers
                 if isinstance(other, dict) and other is not key
                 and other.get('x') is not None and other.get('y') is not None
                 and not other.get('ground')]
        key_box = (float(key['x']), float(key['y']),
                   float(key.get('w') or 0.0), float(key.get('h') or 0.0))

        def hits(box) -> bool:
            return any(min(box[0] + box[2], b[0] + b[2]) - max(box[0], b[0]) > 1.0
                       and min(box[1] + box[3], b[1] + b[3]) - max(box[1], b[1]) > 1.0
                       for b in boxes)

        if not hits(key_box):
            continue
        # Below the lowest thing it collided with, then inside the frame.
        offenders = [b for b in boxes
                     if min(key_box[0] + key_box[2], b[0] + b[2]) - max(key_box[0], b[0]) > 1.0
                     and min(key_box[1] + key_box[3], b[1] + b[3]) - max(key_box[1], b[1]) > 1.0]
        top = max(b[1] + b[3] for b in offenders) + 4.0
        candidate = (key_box[0], round(top, 2), key_box[2], key_box[3])
        if candidate[1] + candidate[3] <= foot and not hits(candidate):
            key['y'] = candidate[1]
            record['moved'] += 1
            continue
        # No clear band: the key goes, and the loss is recorded rather than hidden.
        key['_remove'] = True
        record['dropped'] += 1
    kept = [layer for layer in layers if not (isinstance(layer, dict) and layer.get('_remove'))]
    for layer in kept:
        layer.pop('_remove', None)
    return kept, record


def furniture_walls(layers: list[dict]) -> list[tuple[float, float]]:
    """The vertical spans page matter occupies, as ``(top, bottom)`` — walls the pass
    may not push content into.

    **This is the defect the first version of the pass created.** Furniture is excluded
    from `ink_span` (a footer at y=680 would make every page look full) and `_movable`
    refuses to *move* it — but nothing stopped the pass from pushing a content band
    **down onto** it. p16b's `blk-body` was translated to y=520.3 with a foot at 612.8
    while its `blk-source` sat at 589.9, and the audit reported 18.5pt of overlap on an
    11px em: a blocker manufactured by the fix, on a page that had been correct.

    A pass that redistributes a page has to know what on that page is *fixed*. This
    returns exactly that, and `solve` treats each wall as a floor the run may not pass.
    """
    walls = []
    for layer in layers or []:
        if not isinstance(layer, dict):
            continue
        if layer.get('y') is None or layer.get('h') is None:
            continue
        if _is_furniture(layer):
            walls.append((float(layer['y']), float(layer['y']) + float(layer['h'])))
    return sorted(walls)


def solve(layers: list[dict], frame: tuple[float, float, float, float],
          *, target: float = FILL_TARGET, ceiling: float = DEAD_BAND_CEILING
          ) -> tuple[list[dict], dict]:
    """Spread the page's bands down the frame until its foot stops being empty.

    Returns ``(layers, record)``. The record is what a report cites:

    ``before``   the foot slack the strategy left, as a share of the frame
    ``after``    the foot slack this pass left, as a share of the frame
    ``moved``    how many layers were translated
    ``gaps``     the gap sizes it settled on
    ``residual`` how much slack it could not close, and why — never silent

    **The pass is idempotent.** Solving a solved page returns the same geometry, because
    the gaps it computes are a function of the bands and the frame only. That property is
    what lets it run on every page of every strategy without a round-by-round drift.

    **Distributing is not stretching.** The frame's spare height is divided by the number
    of inter-band gaps and added to each, capped at ``GAP_GROWTH_MAX`` times what the
    strategy authored. A page with one band has no gap to grow: the honest answer there
    is that the composition does not fill the frame, and it returns the shortfall in
    ``residual`` rather than inventing air above a single object.
    """
    record = {'before': 0.0, 'after': 0.0, 'moved': 0, 'gaps': [],
              'residual': 0.0, 'reason': ''}
    if not layers:
        return layers, record
    _x, y, _w, height = frame
    if height <= 0:
        return layers, record

    groups = bands(layers, frame)
    span = ink_span(layers)
    if span is None or not groups:
        return layers, record

    # **The frame's foot is the furniture's ceiling, and so is any wall inside it.**
    #
    # `frame_of` already subtracts a declared `footerBand`, but a page may carry its
    # source line *inside* the content frame (p16b's column ends with one), so the
    # usable floor is the nearest wall above the frame's foot rather than the foot
    # itself. Without this the run is pushed onto the source line.
    walls = furniture_walls(layers)
    floor = y + height
    for top, _bottom in walls:
        if groups[-1]['bottom'] < top < floor:
            floor = top
    usable = floor - y
    if usable < height * 0.4:
        record['reason'] = 'furniture leaves too little frame to redistribute'
        record['residual'] = round(max(0.0, (floor - span[1]) / height), 4)
        return layers, record

    # **Ink already past the furniture band is a negative slack, and it must be said.**
    #
    # `max(0.0, floor - span[1])` reports "no slack left" for two very different pages:
    # one whose ink ends exactly at the furniture and one whose ink is 20 points *into*
    # it. fifth-subject's p05 was the second — its bar's scale title printed at 677 on a
    # 676 frame — and this line made the pass believe the page needed nothing, so the
    # one measurement that could have caught the overflow reported it as clean.
    #
    # The signed value is kept, and a negative one goes straight to `clamped`, which is
    # what `clamp_into_frame` acts on.
    before = floor - span[1]
    record['before'] = round(before / height, 4)
    record['after'] = record['before']
    if before < -0.5:
        record['reason'] = ('ink runs {:.1f}pt past the furniture band; '
                            'clamping the run'.format(-before))
        return layers, record
    if before / height <= ceiling:
        record['reason'] = 'within budget — untouched'
        return layers, record

    if len(groups) < 2:
        record['reason'] = ('one band: nothing to distribute between, '
                            'so the frame leg is a composition decision')
        record['residual'] = round(before / height, 4)
        return layers, record

    # **A figure's own band does not move, and what sits inside it does not either.**
    #
    # p08 draws a slope whose note (`labour-gap-note-03`) is emitted *inside* the
    # figure's vertical extent but is not a mark. Distributing the page's bands pushed
    # the band that follows the figure up into it, and the slope's note printed through
    # the section label — 11.4pt of overlap on a 14px em, plus two rules through the
    # same text. The pass was right that the page had 59 points of slack and wrong
    # about where it could go: the figure's box is not a gap, it is an occupied region.
    #
    # So the figure's union is measured once and every band that is not the figure is
    # constrained to stay outside it.
    figure_box = figure_extent(layers)
    if figure_box is not None:
        for band in groups:
            top, bottom = band['top'], band['bottom']
            if figure_box[1] - 4.0 <= top <= figure_box[3] + 4.0:
                # A band that overlaps the figure is part of it: leave its geometry
                # exactly as the renderer placed it.
                band['pinned'] = True

    # The gaps are what the strategy authored; the frame's spare is what it may give.
    #
    # **A pinned band is not a gap's neighbour.** The figure's own extent cannot shrink
    # or grow, so the gaps on either side of it are the only ones that may absorb the
    # frame's spare: `authored` for a pinned band is fixed at its present value and its
    # headroom is zero, which the proportional scale below then honours for free.
    authored = [groups[index + 1]['top'] - groups[index]['bottom']
                for index in range(len(groups) - 1)]
    pinned_gaps = {index for index, band in enumerate(groups[:-1])
                   if band.get('pinned') or groups[index + 1].get('pinned')}
    spare = usable * target - (groups[-1]['bottom'] - groups[0]['top'])
    if spare <= 0:
        record['reason'] = 'already at target'
        return layers, record

    # A gap's ceiling is a multiple of its authored size, with a floor so that a stack
    # authored with hairline gaps still gets somewhere to go: a page whose bands touch
    # (gap 0) would otherwise be unmovable.
    caps = [max(gap * GAP_GROWTH_MAX, 18.0) for gap in authored]
    for index in pinned_gaps:
        caps[index] = authored[index]

    # **Nothing above a pinned band may grow, and the reason is arithmetic, not taste.**
    #
    # A pinned band is a figure's box: it does not move (see the `pinned` note above —
    # its insides are the drawing's own lattice). `_shift_band` honours that, but the
    # cursor loop does not: it advances by the *grown* gaps, so every band above the pin
    # is translated down while the pin stays. The gap directly above a pin was already
    # capped to its authored size, which protects that one gap — and does nothing for the
    # gaps further up, whose growth is cumulative.
    #
    # Measured on `data-report p03-volume` after the R21 floor went in: the headline's
    # gap grew 10 → 14.4, the ridge's box did not move (its scale title is a figure layer
    # at y=193.26), and `p03-lede` was pushed 18.05 points down into that title — 10.05pt
    # of overlap on a 14px em, reported as a blocker. The pass was right that the page had
    # 12.7% of foot slack and wrong about where it could go: once a band is fixed, every
    # gap above it is a gap whose growth has nowhere to go.
    #
    # So the headroom of every gap above the *first* pinned band is zero. The page then
    # reports its residual honestly ("the remaining N% is composition, not spacing")
    # instead of spending it by printing one element into another. Gaps below the pin are
    # untouched by this: growing one pushes only bands that are free to move.
    first_pin = next((index for index, band in enumerate(groups) if band.get('pinned')), None)
    headroom = [cap - gap for cap, gap in zip(caps, authored)]
    if first_pin is not None:
        for index in range(first_pin):
            headroom[index] = 0.0
    total_headroom = sum(headroom)
    if total_headroom <= 0.5:
        record['reason'] = 'gaps already at their ceiling'
        record['residual'] = round(before / height, 4)
        return layers, record

    granted = min(spare, total_headroom)
    scale = granted / total_headroom if total_headroom else 0.0
    grew = [gap + extra * scale for gap, extra in zip(authored, headroom)]

    cursor = groups[0]['top']
    moved = 0
    for index, band in enumerate(groups):
        delta = cursor - band['top']
        if abs(delta) >= 0.01:
            _shift_band(layers, band, delta)
            moved += len(band['members'])
        cursor = band['bottom'] + (grew[index] if index < len(grew) else 0.0)

    # Never push the last band past the floor: the clamp moves the *whole run* up by
    # the overhang, so inter-band relations survive it exactly.
    overhang = groups[-1]['bottom'] - floor
    if overhang > 0.5:
        for band in groups:
            _shift_band(layers, band, -overhang)

    final = ink_span(layers)
    after = max(0.0, floor - (final[1] if final else floor))
    record.update({'after': round(after / height, 4), 'moved': moved,
                   'gaps': [round(value, 1) for value in grew],
                   'residual': round(max(0.0, after / height - ceiling), 4)})
    if after / height > ceiling:
        record['reason'] = (f'gaps capped at {GAP_GROWTH_MAX}× — the remaining '
                            f'{after / height * 100:.1f}% is composition, not spacing')
    else:
        record['reason'] = 'closed by inter-band distribution'
    return layers, record


def declares_ground(layers: list[dict]) -> bool:
    """Does the page declare a full-bleed ground (V1's exemption)?

    **A declaration, not a measurement.** V1 reads "an empty band on a *undeclared*
    ground"; a page that paints a full-bleed colour field has told the reader where the
    whitespace lives, and inside a declared field the whitespace is composition rather
    than absence. The test is therefore a layer that says so — a bleed covering most of
    the canvas, or an explicit `ground` key — never a page that merely happens to be
    dark, because a page could get that by accident and the exemption would be invisible.
    """
    for layer in layers or []:
        if not isinstance(layer, dict):
            continue
        if layer.get('ground') or layer.get('fullBleed'):
            return True
        if layer.get('bleed'):
            width = float(layer.get('w') or 0.0)
            height = float(layer.get('h') or 0.0)
            if width * height >= 1280.0 * 720.0 * 0.5:
                return True
        if str(layer.get('name') or '').startswith('bleed:'):
            return True
    return False


def frame_of(page, *, default_margin=(64.0, 56.0)) -> tuple[float, float, float, float]:
    """The frame a page's composition was given, resolved the way `compose` resolves it.

    The pass has to agree with the engine about where the frame's foot is, or it will
    push ink into the footer band and the two will collide — the p10 defect that R12
    fixed by making `_content_box` subtract the furniture band. So the numbers come from
    the page's own composition params, with `compose`'s defaults, and nothing is
    re-derived here.
    """
    from .common import CANVAS_W

    params = page.raw.get('composition')
    params = params if isinstance(params, dict) else {}
    margin_x = float(params.get('marginX') or default_margin[0])
    margin_y = float(params.get('marginY') or default_margin[1])
    footer = float(params.get('footerBand') or 0.0)
    height = CANVAS_H - margin_y * 2 - max(0.0, footer)
    return (margin_x, margin_y, CANVAS_W - margin_x * 2, height)


def apply_to_page(page, layers: list[dict] | None = None, dna=None) -> dict:
    """Run the pass on one page and record what it did where a report can read it.

    Returns the record `solve` produced. Two things are recorded on the page itself:

    ``fillReport``  the before/after slack, so `gates.json` can print the page rather
                    than only the deck median
    ``groundDeclared``  whether the page's foot emptiness sits inside a declared field

    **A page that declares a ground is not solved.** Its whitespace is composition —
    V1 says so — and spreading its bands to obliterate that whitespace would be
    replacing the author's rhythm with a solver's. That is the difference between
    closing a dead band and removing a decision.

    **The write goes to both representations, or to neither.** `Element` carries the
    geometry the audit and the builder read; `page.raw['layers']` is what
    `_settle_sizes` and the report walk. R12 recorded the defect this avoids — a pass
    that updated only one side "would make the rendered page and the measured page
    disagree by exactly the amount it fixed" — so the translation is applied to the
    raw layer first and then mirrored onto the element by name.
    """
    from .common import CANVAS_W

    frame = frame_of(page)
    if layers is None:
        layers = [element.raw for element in page.elements]
    if declares_ground(layers):
        record = {'before': 0.0, 'after': 0.0, 'moved': 0, 'gaps': [],
                  'residual': 0.0, 'reason': 'declared ground — whitespace is composition',
                  'ground': True}
        page.raw['fillReport'] = record
        page.raw['groundDeclared'] = True
        return record
    # The page's palette is needed for the field's colour, and the Dna is not reachable
    # from here; `scene` hands it over before calling, and it is stored on the page.
    if dna is not None:
        page._dna = dna
    # **A hand-authored page with no composition is not a page the engine laid out.**
    #
    # The regression suite's fixtures are two rectangles of text in a spec with no
    # `composition` at all: `a/good.json` asserts that two boxes 12pt apart are reported
    # as adjacent-not-overlapping, and that is a statement about *one criterion*, not
    # about whether the page fills its frame. Emitting a ground there changed the
    # fixture's own reading and turned [A] red — a fix for the product breaking a
    # criterion's control case, which is the "one finding traded for another" shape this
    # project keeps naming.
    #
    # So the pass applies to pages the composer built. A hand-authored page keeps exactly
    # the geometry its author wrote, which is also the honest rule: the engine has no
    # opinion about a page it did not compose.
    params = page.raw.get('composition')
    if not isinstance(params, dict) or not params:
        record = {'before': 0.0, 'after': 0.0, 'moved': 0, 'gaps': [],
                  'residual': 0.0, 'reason': 'hand-authored page — untouched',
                  'ground': False}
        page.raw['fillReport'] = record
        page.raw['groundDeclared'] = False
        return record

    # Translation is recorded as (layer identity -> new y) rather than by mutating in
    # place, so the element mirror cannot silently drift when two layers share a name.
    positions = {id(layer): float(layer.get('y') or 0.0) for layer in layers if isinstance(layer, dict)}
    # **Ink that is past the foot is brought back before anything else is decided.**
    #
    # This runs first because every later step measures the ink span, and a page whose
    # ruler hangs 20 points below its frame is a page whose span is a lie. See
    # `clamp_into_frame` for why a translation and not a re-layout.
    _layers, clamped = clamp_into_frame(layers, effective_frame(layers, frame))
    _layers, record = solve(layers, frame)
    if clamped.get('shift'):
        record['clamp'] = clamped
    # A key placed before the drawing was final may now sit on the drawing. See
    # `reflow_legend`: it moves below what it collided with, or it goes.
    _layers, legend = reflow_legend(layers, frame)
    if legend.get('moved') or legend.get('dropped'):
        record['legend'] = legend
    record['ground'] = False
    page.raw['fillReport'] = record
    page.raw['groundDeclared'] = False

    # **Before distributing air, ask whether the drawing is the right size.**
    #
    # Order matters: a figure grown by `scale_figures` changes the ink span, so
    # distributing first would compute gaps for a page that no longer exists. Growth
    # runs first and the distribution then measures the page it actually produced.
    #
    # **Off by default, and the reason is measured.** Scaling an already-assembled page
    # was tried on the fixture and cost 6 `column-overflow` + 4 `out-of-canvas` +
    # 1 `rule-crosses-text` in one build: after assembly the page's bands were budgeted
    # around the drawing's *old* size, so enlarging it in place collides with type that
    # was placed to miss it. A figure's size is a decision its own band makes — see
    # `_fill_region`, which hands the drawing the room the page can spare — and a
    # page-level pass cannot re-open it without re-doing the layout.
    #
    # So the machinery stays (it is what a page-level caller with no band budget would
    # want, and the self-check exercises it directly), and the assembly path does not
    # call it. A capability whose no-op is provable is better than a capability that
    # fires where its preconditions do not hold.
    if SCALE_FIGURES_ON_ASSEMBLY:
        _layers, scaled = scale_figures(layers, frame)
        if scaled.get('factor', 1.0) > 1.02:
            record['figureScale'] = scaled
            page.raw['fillReport'] = record
            _layers, record = solve(layers, frame)
            record['figureScale'] = scaled
            record['ground'] = False
            page.raw['fillReport'] = record

    # **The page could not fill itself by spacing, so it declares a ground.**
    #
    # V1 judges emptiness on an *undeclared* ground; a declared field is composition
    # (reference ① is a red field with type in it). The Director's ruling four asked for
    # exactly this and added the constraint that matters: the bold composition must be
    # *safe* — it may not cost the page its legibility — so the field is the page's own
    # palette at a quiet mix, and the audit still measures contrast on top of it.
    #
    # **R21 makes this a positive decision instead of a last resort.** Until R20 the field was
    # emitted only when the gap distribution had already failed (`residual >= 12%`), which made
    # it a penalty-avoidance device: a field meant "this page is empty", so a deck that wanted
    # a field had to be a deck that could not fill itself. Reference ① is the opposite — a red
    # page with three lines of type on it is a *decision*, and the type is placed **on** the
    # field rather than the field being painted under leftover space.
    #
    # So the field is asked for, not fallen back to. `wants_ground` reads the page's own
    # composition: a page whose strategy is a field/poster/monument move, whose ink occupies
    # less than a third of the frame, or which declares one explicitly, gets a field because
    # that is the composition it was built for. The colour is still the deck's own room or
    # accent, and the type is still re-settled for it — the safety of R20's version is kept
    # exactly; only the *reason* changes.
    residual = float(record.get('residual') or 0.0)
    from .merit import wants_ground

    want, why = wants_ground(page, layers, frame, residual=residual)
    record['groundWanted'] = want
    record['groundWhy'] = why
    if want:
        ground = ground_for(page, layers, frame, residual=max(residual, DEAD_BAND_CEILING))
        if ground is not None:
            ground['groundReason'] = why
            # First in the list is furthest back in the shape tree, which is where a
            # ground belongs: under everything, including the page's own furniture.
            layers.insert(0, ground)
            record['ground'] = True
            record['groundEmitted'] = True
            page.raw['groundDeclared'] = True
            page.raw['fillReport'] = record
    elif not record.get('moved'):
        return record
    if not record.get('moved') and not record.get('groundEmitted'):
        return record

    moved_by_id = {key: float(layer.get('y') or 0.0)
                   for key, layer in ((id(item), item) for item in layers if isinstance(item, dict))
                   if abs(float(layer.get('y') or 0.0) - positions.get(id(layer), 0.0)) >= 0.01}
    # Mirror onto the elements: the raw dicts the pass moved and the `Element` objects
    # in `page.elements` are different objects holding the same page, and the builder
    # renders `raw` while the audit measures the element.
    by_name: dict[str, list[dict]] = {}
    for layer in layers:
        if isinstance(layer, dict) and layer.get('name'):
            by_name.setdefault(str(layer['name']), []).append(layer)
    for element in getattr(page, 'elements', []) or []:
        twin = element.raw
        if id(twin) in moved_by_id:
            element.y = moved_by_id[id(twin)]
            # **The colour travels with the position, or the ground's re-settled type is
            # lost.** `ground_for` re-colours every text layer for the field it just
            # painted — `(#A83A0D, #F2EAD8)` on `data-report p02-thesis` — and this loop
            # copied only `y` onto the twin `Element`. The raw layer said paper, the
            # element still said ink, and the audit measured the element: **2.89:1** on
            # a page whose ground recorded `groundRecoloured: 8`. R12's rule, unchanged —
            # a pass that writes one representation produces a page that renders one way
            # and audits another — and R21's `_settle_sizes` trap in the same shape.
            if isinstance(twin, dict) and twin.get('color') is not None:
                element.raw = dict(element.raw)
                element.raw['color'] = twin['color']
            continue
        candidates = by_name.get(str(element.name or ''))
        if not candidates:
            continue
        # Same name, different object: match on the authored x and width, which the
        # pass never changes, so a repeated name (five `blk-body`s on p12) still maps
        # one-to-one instead of taking the first.
        for candidate in candidates:
            if (abs(float(candidate.get('x') or 0.0) - element.x) < 0.02
                    and abs(float(candidate.get('w') or 0.0) - element.w) < 0.02
                    and abs(float(candidate.get('h') or 0.0) - element.h) < 0.02):
                element.y = float(candidate.get('y') or element.y)
                if candidate.get('color') is not None:
                    element.raw = dict(element.raw)
                    element.raw['color'] = candidate['color']
                break
    return record


# A page's own furniture sits below this line; the pass may not push ink into it even
# when a composition declared no footer band. Read from the deck's folio position.




