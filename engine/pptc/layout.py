"""The layout engine: relationships, auto-fit growth, and composition metrics.

Two responsibilities live here.

*Resolution* turns a page's declared relationships into absolute boxes: an
element may be attached to another element's edge, aligned to a shared axis, or
grown to the height its text actually needs.  This is what lets a page be
authored as intent (``attach bottom to 'monolith', offset 28``) instead of
hand-computed magic numbers, without imposing a grid.

*Composition analysis* measures the resulting page the way a designer's eye
does: where the visual weight sits, whether the page is balanced or deliberately
thrown, how much air it has, how many distinct hue/size steps it uses, and how
similar it is to the other pages.  The audit engine consumes these numbers.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .common import CANVAS_H, CANVAS_W, EDGE_CUT, clamp
from .measure import text_width
from .scene import Element, Page, Spec
from .typography import measure_text

SAFE_MARGIN = 56.0
# ``EDGE_CUT`` is imported rather than redeclared: the scene settles page furniture
# against the same number the audit judges it by, and two constants with one name is
# how a fix in one place becomes a finding in the other.
__all__ = ['content_box', 'resolve_page', 'Composition', 'analyse', 'analyse_spec',
           'focal_ratio', 'SAFE_MARGIN', 'EDGE_CUT', 'OPTICAL_INDENTS', 'MISALIGNMENT_WINDOW']

# ---------------------------------------------------------------- optical indents --
#
# **Two numbers, and the round before this one could not say how many there were.**
#
# `near-misalignment` asks "does this page align its left edges to one system". The answer it
# got was "this page has 4+ distinct 1.5–9px gaps", and the gaps came from everywhere: a
# 6pt bar label inset, a 2pt tick clearance, a 4pt caption offset, an 8pt card pad. Twelve
# rounds of evidence show the *page* offsets clustering on two values — 4 (a column that is
# optically inset from the margin) and 2 (a run of type that hangs a hair inside its box) —
# while everything else was a figure's internal arithmetic that the criterion was never about.
#
# So the two page-level indents are named here, in the module the audit reads, and
# `_offset_class` decides which pairs the criterion is allowed to look at. The numbers below
# are *the engine's vocabulary*, not tuned thresholds: a page that wants to sit 4px inside a
# column has a name for it, and a page that invents a fifth value is reported for it.
OPTICAL_INDENTS = (2.0, 4.0)

# The band the criterion looks at. It used to be `1.5 <= delta <= 9.0` written inside
# `audit._check_geometry`; naming it here lets the classification and the check agree, and
# lets a report print the window it was judged in.
MISALIGNMENT_WINDOW = (1.5, 9.0)

# **Two boxes have to be near each other vertically before their x-edges can look
# misaligned.** This is the second half of the same narrowing as `_offset_class`, and it is
# the half that a class census cannot see: p08's ridge draws its tick labels at x=58–76 and
# the page's own column begins at x=56, so the pair is 2px apart — but the tick labels sit in
# the figure's band and the column's first paragraph sits 200px below it. No reader compares
# the left edge of a scale label with the left edge of a paragraph on another row, and the
# criterion was counting that pair anyway: on p08 it produced 22 of the page's 37 peers.
#
# The value is one line of body type. Nearer than that and the eye reads the two edges in one
# glance; further and they are two different parts of the page.
ADJACENCY_PX = 24.0


def content_box(page: Page) -> tuple[float, float, float, float]:
    """Union of opaque elements, used for balance and whitespace maths."""
    boxes = [el.bounds() for el in page.elements if not el.decorative and el.area > 0]
    if not boxes:
        return (0.0, 0.0, 0.0, 0.0)
    left = min(box[0] for box in boxes)
    top = min(box[1] for box in boxes)
    right = max(box[2] for box in boxes)
    bottom = max(box[3] for box in boxes)
    return (left, top, right - left, bottom - top)


# ------------------------------------------------------------- resolution --

def _find(page: Page, key: str) -> Element | None:
    if not key:
        return None
    for element in page.elements:
        if element.name == key or element.name == f'#{key}':
            return element
        if element.raw.get('id') == key:
            return element
    return None


def _apply_attach(page: Page, element: Element) -> None:
    spec = element.raw.get('attach')
    if not isinstance(spec, dict):
        return
    target = _find(page, str(spec.get('to') or ''))
    if target is None:
        return
    edge = str(spec.get('edge') or 'bottom').lower()
    offset = float(spec.get('offset') or 0)
    tx, ty, tw, th = target.bounds()
    if edge == 'bottom':
        element.y = ty + th + offset
        if spec.get('align') == 'left':
            element.x = tx
        elif spec.get('align') == 'right':
            element.x = tx + tw - element.w
        elif spec.get('align') == 'center':
            element.x = tx + tw / 2 - element.w / 2
    elif edge == 'top':
        element.y = ty - element.h - offset
        if spec.get('align') == 'left':
            element.x = tx
        elif spec.get('align') == 'right':
            element.x = tx + tw - element.w
    elif edge == 'left':
        element.x = tx - element.w - offset
        if spec.get('align') == 'top':
            element.y = ty
        elif spec.get('align') == 'bottom':
            element.y = ty + th - element.h
        elif spec.get('align') == 'center':
            element.y = ty + th / 2 - element.h / 2
    elif edge == 'right':
        element.x = tx + tw + offset
        if spec.get('align') == 'top':
            element.y = ty
        elif spec.get('align') == 'bottom':
            element.y = ty + th - element.h
        elif spec.get('align') == 'center':
            element.y = ty + th / 2 - element.h / 2
    elif edge in ('center', 'centre'):
        element.x = tx + tw / 2 - element.w / 2
        element.y = ty + th / 2 - element.h / 2


def _apply_growth(element: Element, dna, measurements: dict) -> None:
    """Grow or shrink a text box to the height its content needs."""
    if element.kind != 'text':
        return
    fit = str(element.raw.get('fit') or 'none').lower()
    if fit not in ('grow', 'shrink', 'exact'):
        return
    measured = measurements.get((id(element)))
    if measured is None:
        return
    need = measured['height'] + float(element.raw.get('inset') or 0) * 2
    anchor = str(element.raw.get('anchor') or 'top').lower()
    if fit == 'grow':
        if need > element.h:
            if anchor in ('bottom',):
                element.y -= (need - element.h)
            elif anchor in ('middle', 'center', 'centre'):
                element.y -= (need - element.h) / 2
            element.h = need
    elif fit == 'shrink':
        element.h = max(8.0, min(element.h, need + 2))
    elif fit == 'exact':
        element.h = need


def _fit_wrap(element: Element, dna, measurements: dict, page: Page) -> None:
    """Widen an ``exact`` text box until its longest line stops wrapping.

    ``fit: "exact"`` means "the box is the text's bounding box". A narrow box
    forces a wrap, and then the height grows instead — which is the opposite of
    what a headline wants. So for non-wrapping text the width is grown to the
    longest line, and the declared ``w`` is treated as a hint for where wrapping
    *may* begin.
    """
    if element.kind != 'text':
        return
    if str(element.raw.get('fit') or '').lower() != 'exact':
        return
    if element.raw.get('wrap') is not False:
        return
    for _ in range(3):
        measured = measurements.get(id(element))
        if not measured:
            return
        widest = measured.get('widestLine') or 0.0
        if widest <= element.w or widest <= 0:
            return
        grow = widest - element.w + 1.0
        element.w = widest + 1.0
        # keep the declared edge fixed: a left-anchored box grows rightwards
        align = str(element.raw.get('align') or 'left').lower()
        if align in ('right',):
            element.x -= grow
        elif align in ('center', 'centre'):
            element.x -= grow / 2.0
        measurements[id(element)] = measure_text(
            element.raw, dna, element.w, max(element.h, 8.0))


def resolve_page(page: Page, dna) -> dict:
    """Place every element and return per-element measurements."""
    measurements: dict = {}
    for element in page.elements:
        _apply_attach(page, element)

    # measured once with declared boxes, then again after growth (stable because
    # growth only ever depends on width, which resolution never changes)
    for _ in range(3):
        for element in page.elements:
            if element.kind == 'text':
                measurements[id(element)] = measure_text(
                    element.raw, dna, element.w, max(element.h, 8.0))
                _fit_wrap(element, dna, measurements, page)
                _apply_growth(element, dna, measurements)
    for element in page.elements:
        if element.kind == 'text':
            measurements[id(element)] = measure_text(
                element.raw, dna, element.w, max(element.h, 8.0))
    return measurements


# -------------------------------------------------------------- metrics ----

@dataclass
class Composition:
    page_id: str
    role: str
    coverage: float
    density: float
    whitespace: float
    centroid: tuple[float, float]
    balance: float
    focal: tuple[float, float]
    fill_quadrants: list[float]
    type_sizes: list[float]
    oversized_ratio: float
    overlap_pairs: int
    off_safe_area: list[str]
    out_of_canvas: list[str]
    signature: str
    text_elements: int
    image_elements: int
    shape_elements: int
    hue_count: int
    alignment_offsets: list[float]
    # The class census beside the flat list: `self` / `bound` / `figure` / `peer`, with the
    # peer offsets kept separately because they are the only ones `near-misalignment` is
    # about. `alignment_classes` carries the counts so a report can print all four and show
    # what the criterion was reading before this round (see `analyse`).
    alignment_peer: list[float] = field(default_factory=list)
    alignment_classes: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            'page': self.page_id,
            'role': self.role,
            'coverage': round(self.coverage, 3),
            'density': round(self.density, 3),
            'whitespace': round(self.whitespace, 3),
            'balance': round(self.balance, 3),
            'centroid': [round(self.centroid[0], 1), round(self.centroid[1], 1)],
            'focal': [round(self.focal[0], 1), round(self.focal[1], 1)],
            'fillQuadrants': [round(v, 3) for v in self.fill_quadrants],
            'oversizedRatio': round(self.oversized_ratio, 3),
            'overlapPairs': self.overlap_pairs,
            'offSafeArea': self.off_safe_area,
            'outOfCanvas': self.out_of_canvas,
            'signature': self.signature,
            'typeSizes': [round(v, 1) for v in self.type_sizes],
            'hueCount': self.hue_count,
            'counts': {
                'text': self.text_elements,
                'image': self.image_elements,
                'shape': self.shape_elements,
            },
            'alignmentOffsets': [round(v, 1) for v in self.alignment_offsets],
            'alignmentPeer': [round(v, 1) for v in self.alignment_peer],
            'alignmentClasses': dict(self.alignment_classes),
        }


def _offset_class(first, first_side: str, second, second_side: str) -> str:
    """Which population a 1.5–9px x-offset belongs to. See `OPTICAL_INDENTS`.

    Four populations, decided from the emitted layer's own declarations rather than from
    its name:

    ``self``    the same element's left and right edge — the pair is its width
    ``bound``   a label bound to a mark (`forNode`) and that mark: the label is centred on
                or attached to it by `operators.annotate`, so the offset is the attachment
    ``figure``  two layers of one drawing, identified by `figureId`, which `figrender`
                stamps on everything it emits. A figure's internal geometry is a *drawing's*
                arithmetic — a tick is 6pt long, a card is padded from its caption — and
                holding it to the page's column grid would flatten every figure into one.
    ``peer``    anything left over: two unrelated elements, which is the only class
                `near-misalignment` is about.

    A pair can be `bound` and `figure` at once (a card's caption inside a figure). The order
    below decides it: `self` first because it is a fact about one box, `bound` next because a
    binding is the stronger statement of relation, then `figure`.
    """
    if first is second:
        return 'self'
    raw_a = first.raw or {}
    raw_b = second.raw or {}
    if raw_a.get('forNode') is not None or raw_b.get('forNode') is not None:
        return 'bound'
    figure_a = str(raw_a.get('figureId') or '').strip()
    figure_b = str(raw_b.get('figureId') or '').strip()
    if figure_a and figure_a == figure_b:
        return 'figure'
    # **Vertical separation decides whether two unrelated edges are comparable at all.**
    # A left edge 2px from another left edge is a misalignment only if the two boxes are on
    # the same visual row; 200px apart they are two different bands of the page and no
    # reader puts them side by side. See `ADJACENCY_PX`.
    vertical_gap = max(
        second.y - (first.y + first.h),
        first.y - (second.y + second.h))
    if vertical_gap > ADJACENCY_PX:
        return 'apart'
    return 'peer'


def _hex_colours(node, out: set) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ('color', 'colors', 'fill', 'stroke', 'lineColor', 'trackColor') or key.endswith('Color'):
                if isinstance(value, str) and value.startswith('#'):
                    out.add(value.upper()[:7])
                elif isinstance(value, list):
                    for item in value:
                        if isinstance(item, str) and item.startswith('#'):
                            out.add(item.upper()[:7])
                        elif isinstance(item, dict) and isinstance(item.get('color'), str):
                            out.add(item['color'].upper()[:7])
            _hex_colours(value, out)
    elif isinstance(node, list):
        for item in node:
            _hex_colours(item, out)


def _signature(page: Page) -> str:
    """A coarse geometric fingerprint used to detect repeated layouts."""
    cells = []
    for element in page.elements:
        if element.decorative or element.area <= 0:
            continue
        col = int(clamp(element.cx / CANVAS_W, 0, 0.999) * 6)
        row = int(clamp(element.cy / CANVAS_H, 0, 0.999) * 4)
        weight = 'L' if element.area > CANVAS_W * CANVAS_H * 0.12 else (
            'M' if element.area > CANVAS_W * CANVAS_H * 0.03 else 's')
        cells.append(f'{row}{col}{weight}')
    return ''.join(sorted(cells))


def _painted_area(page: Page, resolution: int = 64) -> float:
    """Union of opaque element footprints, by coarse rasterisation.

    Summing element areas double-counts every overlap: a full-bleed image with a
    gradient veil over it reports 138% coverage on a page that is simply one
    photograph and a gradient. Coverage should answer "how much of the frame is
    painted", so overlapping area counts once.
    """
    opaque = [el for el in page.elements if el.area > 0 and not el.decorative]
    if not opaque:
        return 0.0
    cell_w = CANVAS_W / resolution
    cell_h = CANVAS_H / max(1, int(round(resolution * CANVAS_H / CANVAS_W)))
    cols = resolution
    rows = int(round(resolution * CANVAS_H / CANVAS_W))
    grid = bytearray(cols * rows)
    for element in opaque:
        x0, y0, x1, y1 = element.bounds()
        c0 = max(0, int(x0 // cell_w))
        c1 = min(cols - 1, int(x1 // cell_w))
        r0 = max(0, int(y0 // cell_h))
        r1 = min(rows - 1, int(y1 // cell_h))
        for row in range(r0, r1 + 1):
            base = row * cols
            for col in range(c0, c1 + 1):
                grid[base + col] = 1
    return sum(grid) / float(cols * rows) * (CANVAS_W * CANVAS_H)


def _overlap(a: Element, b: Element) -> float:
    ax0, ay0, ax1, ay1 = a.bounds()
    bx0, by0, bx1, by1 = b.bounds()
    dx = min(ax1, bx1) - max(ax0, bx0)
    dy = min(ay1, by1) - max(ay0, by0)
    if dx <= 0 or dy <= 0:
        return 0.0
    return dx * dy


def analyse(page: Page, dna, measurements: dict | None = None) -> Composition:
    measurements = measurements or {}
    opaque = [el for el in page.elements if el.area > 0 and not el.decorative]
    total_area = _painted_area(page)
    coverage = clamp(total_area / (CANVAS_W * CANVAS_H), 0, 2)

    weight = 0.0
    wx = 0.0
    wy = 0.0
    quadrants = [0.0, 0.0, 0.0, 0.0]
    focal_w = -1.0
    focal = (CANVAS_W / 2, CANVAS_H / 2)
    type_sizes = []
    max_size = 0.0
    for element in page.elements:
        # Atmospheric layers (veils, ghost type, grain) cover the frame by design.
        # Letting them carry visual weight pins every centroid to the centre and
        # makes the focus test meaningless.
        if element.decorative:
            continue
        area = element.area
        if area <= 0:
            continue
        local = 1.0
        if element.kind == 'text':
            measured = measurements.get(id(element))
            size = float(element.raw.get('size') or 24)
            type_sizes.append(size)
            max_size = max(max_size, size)
            glyphs = len((measured or {}).get('text') or element.raw.get('text') or '')
            local = 1.0 + min(2.0, glyphs / 120.0)
        elif element.kind == 'image':
            local = 1.35
        elif element.kind == 'data':
            local = 1.15
        if element.opacity < 40:
            local *= 0.5
        contribution = area * local
        weight += contribution
        wx += element.cx * contribution
        wy += element.cy * contribution
        # **An element's area belongs to every quadrant it actually covers.**
        #
        # This was `idx = (0 if cy < h/2 else 2) + (0 if cx < w/2 else 1)` — one quadrant,
        # chosen by the element's centre point. For anything smaller than a quarter frame
        # that is exact enough. For a **full-bleed plate** it is exactly wrong: the centre
        # of a 1280×720 image is (640, 360), which is neither `< 640` nor `< 360`, so the
        # whole 921,600px² landed in the bottom-right quadrant and `quadrant-clump` reported
        # "78% of the content is in one quadrant" about a page whose image covers all four
        # evenly. Three of the fixture's findings were that artefact — the cover, p10 and
        # the closing page, each with one bleed plate — and the honest count is that those
        # pages have a *clump in the type*, not in the picture.
        #
        # The fix distributes by measured overlap, which is what the metric says it counts.
        # A shape that straddles two quadrants now costs each of them its share, so the
        # reading is about where ink is rather than about which half a centre happened to
        # fall in. `_painted_area` already counts overlapping area once, by grid; this is
        # the same idea applied to the four cells.
        x0, y0, x1, y1 = element.bounds()
        for index, (qx0, qy0) in enumerate(((0.0, 0.0), (CANVAS_W / 2, 0.0),
                                            (0.0, CANVAS_H / 2),
                                            (CANVAS_W / 2, CANVAS_H / 2))):
            qx1 = qx0 + CANVAS_W / 2
            qy1 = qy0 + CANVAS_H / 2
            overlap_w = min(x1, qx1) - max(x0, qx0)
            overlap_h = min(y1, qy1) - max(y0, qy0)
            if overlap_w <= 0 or overlap_h <= 0:
                continue
            share = (overlap_w * overlap_h) / area if area else 0.0
            quadrants[index] += area * share
        if contribution > focal_w:
            focal_w = contribution
            focal = (element.cx, element.cy)

    if weight > 0:
        centroid = (wx / weight, wy / weight)
    else:
        centroid = (CANVAS_W / 2, CANVAS_H / 2)

    # balance: 0 = dead centre, 1 = weight pushed to a corner
    dx = (centroid[0] - CANVAS_W / 2) / (CANVAS_W / 2)
    dy = (centroid[1] - CANVAS_H / 2) / (CANVAS_H / 2)
    balance = clamp((dx ** 2 + dy ** 2) ** 0.5 / 1.414, 0, 1)

    painted = sum(min(1.0, q / (CANVAS_W * CANVAS_H / 4)) for q in quadrants) / 4.0
    quad_total = sum(quadrants) or 1.0
    fill_quadrants = [q / quad_total for q in quadrants]

    overlaps = 0
    for i, a in enumerate(page.elements):
        for b in page.elements[i + 1:]:
            if a.allow_overlap or b.allow_overlap:
                continue
            if a.decorative or b.decorative:
                continue
            if _overlap(a, b) > min(a.area, b.area) * 0.08:
                overlaps += 1

    off_safe = []
    out_canvas = []
    for element in page.elements:
        x0, y0, x1, y1 = element.bounds()
        sides = element.raw.get('bleedEdge')
        allowed = set(sides) if isinstance(sides, list) else set()
        if element.raw.get('bleed'):
            allowed = {'left', 'top', 'right', 'bottom'}
        # `decorative` excuses an element from *composition* judgements — it may
        # be as dense or as off-centre as it likes. It does not excuse it from
        # physics: a decoration that leaves the canvas is still cut off by the
        # projector, and the reader still sees a line that stops mid-air. Only an
        # explicit bleed declaration says "this edge is meant to be the page edge".
        over_left = x0 < -1 and 'left' not in allowed
        over_top = y0 < -1 and 'top' not in allowed
        over_right = x1 > CANVAS_W + 1 and 'right' not in allowed
        over_bottom = y1 > CANVAS_H + 1 and 'bottom' not in allowed
        if over_left or over_top or over_right or over_bottom:
            out_canvas.append(element.label())
            continue
        if element.decorative:
            continue
        # A page is authored with one left/top signature; the *layout* decides it
        # (56 is the default rhythm, not a law). Only content that would be cut by
        # a projector's over-scan matters, so use a hard technical floor.
        if element.raw.get('allowEdge') is True:
            continue
        if (x0 < EDGE_CUT - 0.5 and 'left' not in allowed) or \
           (y0 < EDGE_CUT - 0.5 and 'top' not in allowed) or \
           (x1 > CANVAS_W - EDGE_CUT + 0.5 and 'right' not in allowed) or \
           (y1 > CANVAS_H - EDGE_CUT + 0.5 and 'bottom' not in allowed):
            off_safe.append(element.label())

    colours: set = set()
    _hex_colours(page.raw, colours)
    for element in page.elements:
        found: set = set()
        _hex_colours(element.raw, found)
        colours |= found

    # alignment: x/edge offsets that are *nearly* aligned read as sloppy
    #
    # **The offsets are collected per class, and the class is the finding (R19 T3).**
    #
    # Until this round `alignment_offsets` was one flat list of every pair whose x-edges
    # were 0.5–9px apart, and the audit counted distinct values in it. Measured over the
    # seven decks, that list is four populations:
    #
    #   self     17   one element's own left and right edge — its width
    #   bound   145   a label and the mark it is bound to (`forNode`), by construction
    #   figure  147   two parts of the *same* drawing (a tick and its axis, a card and
    #                 its caption) — a figure's internal geometry is not a page grid
    #   peer    141   two unrelated elements — **the only class the criterion is about**
    #
    # `near-misalignment` fired on six pages while 82% of the offsets it read came from the
    # first three classes: a tick's own 6pt length, a label centred under its mark, a card
    # aligned to the captions it carries. Reporting a page for its figure's internal
    # arithmetic is a criterion measuring an object it did not mean to measure — R10's
    # `_unit_class` and R18's `ROUND_FIELDS` in a third costume.
    #
    # A *figure* is identified by `figureId`, which `figrender` stamps on every layer it
    # emits; two layers with the same non-empty id belong to one drawing. The classification
    # is recorded rather than filtered, so the report can print all four counts and the audit
    # can keep reading one list.
    edges = []
    for element in page.elements:
        if element.decorative:
            continue
        edges.append((element.x, 'left', element))
        edges.append((element.x + element.w, 'right', element))
    offsets = []
    offsets_by_class = {'self': [], 'bound': [], 'figure': [], 'peer': [], 'apart': []}
    for index, (a, a_side, a_el) in enumerate(edges):
        for b, b_side, b_el in edges[index + 1:]:
            delta = abs(a - b)
            if not (0.5 < delta < 9.0):
                continue
            offsets.append(delta)
            offsets_by_class[_offset_class(a_el, a_side, b_el, b_side)].append(delta)

    return Composition(
        page_id=page.label(),
        role=page.role,
        coverage=coverage,
        density=coverage,
        whitespace=clamp(1.0 - coverage, 0, 1),
        centroid=centroid,
        balance=balance,
        focal=focal,
        fill_quadrants=fill_quadrants,
        type_sizes=sorted(set(round(v, 1) for v in type_sizes), reverse=True),
        oversized_ratio=(max_size * 1.0 / max(1.0, CANVAS_W)) if max_size else 0.0,
        overlap_pairs=overlaps,
        off_safe_area=off_safe,
        out_of_canvas=out_canvas,
        signature=_signature(page),
        text_elements=sum(1 for el in page.elements if el.kind == 'text'),
        image_elements=sum(1 for el in page.elements if el.kind == 'image'),
        shape_elements=sum(1 for el in page.elements if el.kind not in ('text', 'image')),
        hue_count=len(colours),
        alignment_offsets=offsets,
        alignment_peer=offsets_by_class['peer'],
        alignment_classes={name: len(values) for name, values in offsets_by_class.items()},
    )


def analyse_spec(spec: Spec) -> list[Composition]:
    out = []
    for page in spec.pages:
        measurements = resolve_page(page, spec.dna)
        out.append(analyse(page, spec.dna, measurements))
    return out


def focal_ratio(comp: Composition) -> float:
    """How far the visual focus sits from the geometric centre, 0..1."""
    dx = (comp.focal[0] - CANVAS_W / 2) / (CANVAS_W / 2)
    dy = (comp.focal[1] - CANVAS_H / 2) / (CANVAS_H / 2)
    return clamp((dx ** 2 + dy ** 2) ** 0.5 / 1.414, 0, 1)
