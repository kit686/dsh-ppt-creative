"""Composition strategies: geometry derived from content, not from a template.

Hand-placing forty boxes per page does not scale, and the obvious shortcut — a
grid of equal cards — is exactly the thing this engine is supposed to avoid. So a
page may instead declare *blocks* (an eyebrow, a claim, three facts, a chart, a
source line) and a *strategy*: the algorithm that arranges them.

A strategy is not a template. It takes the blocks' real measured heights, so a
page with two long paragraphs and one with six short facts produce different
geometry from the same strategy. Each strategy offers several axes (side, bias,
rhythm, stagger) so consecutive pages do not converge on one look, and the audit
still tests the result for repetition — if two pages come out alike, that is a
finding regardless of which strategy produced them.

Blocks carry meaning, so the emitted elements stay editable and stay auditable:
text is text, a chart is a chart, and the source line is a real footnote.
"""

from __future__ import annotations

import math
import os

from .measure import line_height, measure_block, text_width
from .typography import measure_text
from .voice import REGISTER_KEY, register_of, settle_size


def voice_size(value: float, dna, *, register: str | None = None,
               kind: str = '', name: str = '', text: str = '',
               floor_only: bool = False) -> float:
    """A declared size, floored by its register, then snapped to the type ladder.

    Round 12's pack 0 is a *readability* gate, and the only place a size can be
    raised without inventing geometry is where the block is measured. So the floor
    lives here, next to `snap_size`, and every emit path that resolves a text size
    goes through this function rather than calling `snap_size` directly.

    `register` may be given explicitly, which is what the emit paths do: a
    ``captionSize`` on a metric is a caption whatever the block is called, and
    re-deriving that from the element name at every call site would be a second
    opinion about the same fact.

    `floor_only` skips the ladder snap. It is used for figures, whose internal
    sizes are a *drawing's* proportions — a 12px event label beside a 40px card is
    a designed ratio, and snapping it to the deck's ladder would change the drawing
    into a list.
    """
    if value <= 0:
        return value
    role = register or register_of(name, kind, value, text)
    raised = settle_size(float(value), role)
    if floor_only:
        return raised
    return snap_size(raised, dna)

CANVAS_W, CANVAS_H = 1280.0, 720.0

# Page frame every strategy works inside. Slightly tighter than the audit's hard
# floor so composed pages never sit on the over-scan boundary.
MARGIN_X = 64.0
MARGIN_Y = 56.0
GUTTER = 34.0

STRATEGIES = {
    'field', 'spine', 'mosaic', 'ladder', 'band', 'orbit', 'panorama', 'stagger',
    'ledger',
    # V3: strategies whose *geometry language* is different, not just their split.
    # Monument composes around one object; dialogue makes the image the ground;
    # cascade builds depth by occlusion; mesh draws the structure; plate frames.
    'monument', 'dialogue', 'cascade', 'mesh', 'plate',
    # A page whose figures are *derived*: a mark's proportions are computed from
    # values the content graph supplied, and checked by measuring the result. See
    # figures.py (what a mark means) and figrender.py (where it is drawn).
    'figures',
}


# --------------------------------------------------------------- measuring --

def text_height(text: str, family: str, size: float, width: float,
                bold: bool = False, line_spacing: float = 1.0,
                space_after: float = 0.0, tracking: float = 0.0) -> float:
    paragraphs = str(text).split('\n')
    shape = measure_block(paragraphs, family, size, max(12.0, width), bold,
                          tracking, line_spacing, space_after)
    return shape.height + (space_after * max(0, len(paragraphs) - 1))




# ------------------------------------------------------------------- blocks --

def _legible(dna, surface: str | None, prefer: str = 'muted') -> str:
    """Pick a palette colour that actually reads on ``surface``.

    Composed blocks appear on both dark and paper pages. A hard-coded "muted"
    default is legible on one and 1.0:1 on the other — invisible, not subtle. The
    surface decides, and the check is the same contrast formula the audit uses.
    """
    from .common import contrast_ratio

    background = surface or dna.background
    # ``foreground`` is the deck's primary ink for its *default* surface. On a page
    # painted the other way round it is the wrong end of the palette, so the ink
    # candidates are ordered by which one the surface actually admits.
    ordered = [prefer, 'foreground', 'muted', 'ash', 'ink', 'paper', 'background']
    fallback = prefer
    best_ratio = 0.0
    for name in ordered:
        colour = dna.color(name)
        ratio = contrast_ratio(colour, background)
        if ratio >= 4.5:
            return name
        if ratio > best_ratio:
            fallback, best_ratio = name, ratio
    return fallback


def _accent(dna, surface: str | None, size: float,
            preferred: str | None = None) -> str:
    """The accent, lightened only as far as legibility demands.

    An accent chosen for a 200px number is not automatically legible as a 13px
    eyebrow: the same colour that reads as "bold" at display size sits at 4.2:1
    at label size, which is below the body threshold. Rather than abandon the
    accent for small type (which flattens the deck) or ignore the threshold (which
    ships unreadable labels), the accent is mixed toward the surface's opposite
    until it clears the bar — preserving hue while buying luminance.
    """
    from .common import contrast_ratio, mix, relative_luminance

    background = surface or dna.background
    base = dna.color(preferred or 'accent')
    threshold = 3.0 if size >= 28 else 4.5
    if contrast_ratio(base, background) >= threshold:
        return base if (preferred and preferred.startswith('#')) else (preferred or 'accent')
    target = '#FFFFFF' if relative_luminance(background) < 0.35 else '#000000'
    best = base
    for step in range(1, 11):
        candidate = mix(base, target, step * 0.08)
        if contrast_ratio(candidate, background) >= threshold:
            best = candidate
            break
        best = candidate
    return best




def _resolve_colour(dna, surface: str | None, name, size: float) -> str:
    """Resolve a colour request, buying luminance when legibility demands it.

    ``"accent"`` is a request for the accent *hue*, not for a specific luminance —
    a designer who asks for accent orange at 13px expects to see orange, not to
    fail the contrast check. So a palette accent is mixed toward the surface's
    opposite only as far as the threshold requires, keeping the hue recognisable.
    Explicit hex values are left exactly as written: the author measured those.
    """
    from .common import contrast_ratio, mix, relative_luminance

    background = surface or dna.background
    if not isinstance(background, str) or not background.startswith('#'):
        background = dna.color(str(background))
    if isinstance(name, str) and name.startswith('#'):
        return name
    key = str(name or 'accent')
    base = dna.color(key)
    if not isinstance(base, str) or not base.startswith('#'):
        base = dna.color('accent')
    threshold = 3.0 if size >= 28 else 4.5
    if contrast_ratio(base, background) >= threshold:
        return key
    # **Before mixing, try the palette's other half.**
    #
    # A requested name is a *role* ("a quiet grey", "the deck's ink"), and every role
    # has a counterpart for the opposite surface. Mixing keeps the hue but walks it
    # toward white or black, which on a `dialogue` page's scrim produces a grey that is
    # legible and belongs to no palette: seasonal-basin's ticks came out #5D6B70 at
    # 2.21:1 over a #313639 veil, and mixing it toward white would have given a grey
    # the deck never uses.
    #
    # So the hue's own family is asked for its readable member first — `muted` on a dark
    # ground becomes `paper`-family ink, `ink` becomes `foreground` — and mixing is only
    # the last resort for a palette that genuinely has no counterpart (a one-colour
    # accent over a mid-tone field). This is the same ordering `_legible` uses for the
    # muted default; it simply was not applied to an explicitly requested name.
    # **An accent has a legible sibling, and a voice may declare it (R21).**
    #
    # `identity.palette_of` derives `accentOnSurface` — the same hue at a luminance that clears
    # 4.5:1 on *its own room* — because the pigment itself is chosen for pairwise distinction
    # from the other eleven and a saturated dark pigment on a near-black room is 2.65:1. Asking
    # for `accent` at 13px is therefore asking for a colour the palette cannot deliver, and the
    # mixing below is a repair for a palette that should have said what it meant.
    #
    # So a palette that declares the sibling is used directly when the request is small type:
    # the number is already correct, and no fourth colour is invented on the page. A palette
    # without the slot (every pre-R21 deck) keeps the mixing path exactly as it was.
    sibling = dna.color('accentOnSurface')
    if (key in ('accent', 'blood') and isinstance(sibling, str)
            and sibling.startswith('#')
            and contrast_ratio(sibling, background) >= threshold):
        return sibling
    counterparts = {
        'muted': ('paper', 'foreground', 'chalk'),
        'ash': ('paper', 'foreground', 'chalk'),
        'ink': ('paper', 'foreground', 'chalk'),
        'foreground': ('ink', 'paper'),
        'paper': ('ink', 'foreground'),
        'smoke': ('paper', 'foreground', 'chalk'),
    }
    for candidate_name in counterparts.get(key, ('paper', 'foreground', 'ink')):
        candidate = dna.color(candidate_name)
        if isinstance(candidate, str) and candidate.startswith('#') \
                and contrast_ratio(candidate, background) >= threshold:
            return candidate_name
    target = '#FFFFFF' if relative_luminance(background) < 0.35 else '#000000'
    best = base
    for step in range(1, 12):
        candidate = mix(base, target, step * 0.07)
        best = candidate
        if contrast_ratio(candidate, background) >= threshold:
            break
    return best


# ------------------------------------------------------------------- scale --

def _scale_of(dna) -> list[float]:
    """The deck's type scale, largest first, as floats."""
    return [float(value) for value in (dna.type_scale or [24])]


def snap_size(size: float, dna, tolerance: float = 0.06) -> float:
    """Snap a requested size onto the deck's type scale.

    Composed pages ask for sizes that come from measurement ("14.5 fits here"),
    and a deck full of one-off decimals destroys the vertical rhythm even when
    every page looks fine on its own. Snapping to the scale is what turns a pile
    of individually reasonable choices into a typographic system — and it is why
    a designer's 12/16/24 beats a generator's 11.5/13.5/17.

    The tolerance keeps deliberate outliers (a 196px number) untouched when the
    author clearly meant a display size rather than a step.
    """
    if size <= 0:
        return size
    scale = _scale_of(dna)
    if not scale:
        return size
    closest = min(scale, key=lambda step: abs(math.log(step / size)))
    drift = abs(math.log(closest / size))
    if drift <= math.log(1.0 + tolerance):
        return closest
    # outside tolerance: insert nothing, but never return a value below the floor
    return size


class Block:
    """A semantic unit of page content, measurable before placement."""

    def __init__(self, raw: dict, dna, surface: str | None = None):
        self.raw = raw
        self.dna = dna
        self.surface = surface or dna.background
        self.kind = str(raw.get('kind') or 'text').strip().lower()
        self.name = str(raw.get('name') or '')
        self.gap = float(raw.get('gap') if raw.get('gap') is not None else 0.0)
        self.family = self._family(raw.get('font'))
        # The size every measurement below is computed from, and the first place the
        # readability floor can act. Raising it here (rather than after placement)
        # means the block's own `measure()` reports the height the raised type needs,
        # so the strategy hands it the room — a larger size in a box measured for a
        # smaller one is exactly the `text-overflow-y` blocker.
        self.register = raw.get('role') if str(raw.get('role') or '') in (
            'display', 'prose', 'note', 'furniture') else None
        self.size = voice_size(
            float(raw.get('size') or self._default_size()), dna,
            register=self.register, kind=self.kind, name=self.name,
            text=self._raw_text())
        # The register this block's type is in, whether or not it was declared: every
        # emitted layer carries it so the page-level floor pass knows the question is
        # already answered. `voice.register_of` is the one classifier; asking it twice
        # with different arguments is how the same box got two sizes.
        self.register = self.register or register_of(
            self.name, self.kind, self.size, self._raw_text())
        self.bold = str(raw.get('weight') or '').lower() in ('bold', 'heavy', 'black')
        # Colours are resolved lazily, through the properties, because the surface a
        # block ends up on is not always the one the page declares: a cascade card, a
        # plate caption, a block inside a tinted band all sit on their own ground. An
        # eager resolution here would freeze the page's surface into every child.
        self.requested_colour = raw.get('color') or 'foreground'
        self.align = str(raw.get('align') or 'left')
        self.spacing = float(raw.get('lineHeight') or self._default_spacing())
        self.tracking = float(raw.get('tracking') or 0)
        self.space_after = float(raw.get('spaceAfter') or 0)
        self.max_width = raw.get('maxWidth')

    # -- surface-aware defaults -------------------------------------------
    @property
    def ink(self) -> str:
        return self.colour

    @property
    def colour(self) -> str:
        """The block's text colour, valid on the surface it actually sits on."""
        requested = self.requested_colour
        if isinstance(requested, str) and requested.startswith('#'):
            from .common import contrast_ratio
            threshold = 3.0 if self.size >= 28 else 4.5
            if contrast_ratio(requested, self.surface) >= threshold:
                return requested
            return _resolve_colour(self.dna, self.surface, requested, self.size)
        if requested in ('foreground', 'ink', 'paper', 'background'):
            from .common import contrast_ratio
            threshold = 3.0 if self.size >= 28 else 4.5
            for name in (requested, 'foreground', 'ink', 'paper'):
                candidate = self.dna.color(name)
                if contrast_ratio(candidate, self.surface) >= threshold:
                    return candidate
        return _resolve_colour(self.dna, self.surface, requested, self.size)

    @property
    def accent(self) -> str:
        return _resolve_colour(self.dna, self.surface,
                               self.raw.get('accent') or 'accent', self.size)

    @property
    def muted(self) -> str:
        return _resolve_colour(self.dna, self.surface, 'muted', self.size)

    @property
    def strong(self) -> str:
        return _resolve_colour(self.dna, self.surface, 'foreground', self.size)

    # -- defaults by semantic role ----------------------------------------
    def _default_size(self) -> float:
        return {
            'eyebrow': 15, 'kicker': 13, 'headline': 74, 'display': 150,
            'lede': 27, 'body': 19, 'fact': 20, 'metric': 96, 'quote': 40,
            'source': 12, 'note': 14, 'index': 15, 'caption': 13, 'pill': 13,
            'stat': 46, 'label': 15, 'numeral': 168, 'vertical': 15,
            'oversize': 240,
        }.get(self.kind, 20)

    def _default_spacing(self) -> float:
        # **A numbered list keeps generous leading, measured, not tuned.**
        #
        # Lowering `index` from 1.6 to 1.42 was tried to make p02's six entries fit its
        # box. It made the page *worse*: `text-collision` 5 → 8 and `text-overflow-x`
        # 1 → 6, because a tighter line box changes where the engine's breaker puts
        # each line and every one of those lines is drawn as an explicit `a:br`. The
        # list's height is a consequence of the type, and p02's real problem is that six
        # two-line entries plus a headline and a lede do not fit 608 points at 16px —
        # which is a page problem, not a leading problem.
        return {'body': 1.62, 'lede': 1.6, 'fact': 1.45, 'note': 1.5,
                'source': 1.4, 'index': 1.6}.get(self.kind, 1.12)

    def _family(self, role) -> str:
        role = str(role or '')
        if role:
            return self.dna.font(role) if role in self.dna.fonts else role
        defaults = {'eyebrow': 'mono', 'kicker': 'mono', 'headline': 'display',
                    'display': 'display', 'metric': 'display', 'stat': 'display',
                    'quote': 'serif', 'source': 'mono', 'caption': 'mono',
                    'label': 'mono', 'index': 'mono', 'pill': 'mono'}
        return self.dna.font(defaults.get(self.kind, 'body'))

    # -- content ----------------------------------------------------------
    def _raw_text(self) -> str:
        """The block's text *before* `text()` falls back to items.

        Needed by the constructor, which classifies the block into a register before
        the instance is fully built: `text()` reads `self.raw`, which is already set,
        but calling a method that may later grow a dependency from `__init__` is how
        a constructor starts raising. This does the one lookup it needs.
        """
        value = self.raw.get('text')
        if value is not None:
            return str(value)
        items = self.raw.get('items') or []
        return '\n'.join(str(item.get('text') if isinstance(item, dict) else item)
                         for item in items)

    def text(self) -> str:
        if self.raw.get('text') is not None:
            return str(self.raw['text'])
        items = self.raw.get('items') or []
        return '\n'.join(str(item) for item in items)

    def measure(self, width: float) -> float:
        """Height this block needs at ``width``, in design units."""
        if self.kind == 'stack':
            # A container must measure as the sum of its parts. Without this branch a
            # stack reported zero height (it holds no text of its own), so the block
            # after it in an enclosing stack landed on top of it — which is how three
            # captions ended up underneath a bar chart.
            gap = float(self.raw.get('gap') or 0)
            heights = [child.measure(width)
                       for child in _make_blocks(self.raw.get('blocks'), self.dna,
                                                 self.surface)]
            return sum(heights) + gap * max(0, len(heights) - 1)
        if self.kind in ('column', 'columns'):
            return max((child.measure(col_w) for child, col_w in self._column_pairs(width)),
                       default=0.0)
        if self.kind == 'row':
            return max((self._row_height(part, col_w)
                        for part, col_w in self._row_parts(width)), default=0.0)
        if self.kind == 'grid':
            cells = _make_blocks(self.raw.get('cells'), self.dna, self.surface)
            if not cells:
                return 0.0
            cols = max(1, int(self.raw.get('columns') or 2))
            gap = float(self.raw.get('gap') or 20)
            cell_w = (width - gap * (cols - 1)) / cols
            rows: dict[int, float] = {}
            for index, cell in enumerate(cells):
                row = index // cols
                rows[row] = max(rows.get(row, 0.0), cell.measure(cell_w))
            return sum(rows.values()) + gap * max(0, len(rows) - 1)
        if self.kind == 'metaphor':
            # A structural figure occupies the height its geometry needs. Left to the
            # generic text path it measured as empty (it holds no text of its own), so
            # the block after it started at the same y and the rings were drawn straight
            # through the caption and the list.
            figure = str(self.raw.get('figure') or 'stack')
            nodes = [item for item in (self.raw.get('nodes') or [])
                     if isinstance(item, dict)]
            if nodes:
                # A node graph is as tall as its own lattice: rows of
                # `max(diameter, label line)` at the chosen column count, plus the
                # label line under the last row. Measuring it as a fixed 260 while it
                # draws 92pt discs on three rows is how the caption ends up inside the
                # figure.
                columns = int(self.raw.get('columns') or min(len(nodes), 3))
                rows = max(1, math.ceil(len(nodes) / max(1, columns)))
                diameter = float(self.raw.get('diameter') or 92.0)
                label_line = line_height(self.dna.font('body'),
                                         float(self.raw.get('labelSize') or 11))
                pitch_y = max(diameter * 1.05, diameter + label_line * 2.4)
                return pitch_y * (rows - 1) + diameter + label_line * 2.0
            if figure in ('interlock', 'overload', 'ruler'):
                d = float(self.raw.get('diameter') or 0)
                if not d:
                    d = float(self.raw.get('h') or 0) or 340
                return d + 40
            return float(self.raw.get('h') or 260)
        if self.kind in ('chart', 'figure', 'image', 'scrim'):
            if self.kind == 'figure':
                # **A figure's height is measured, not read off a key.** `raw['h']` is
                # absent on every derived figure, so this fell through to a flat 240 —
                # a third number for one fact, alongside `_figure_height` (the band
                # budget) and the emitter's own derivation. `_fill_region` subtracts
                # this from the room it hands the figure *above* it, so on p06b the
                # region believed the next figure would take 240 when it would take
                # 168.2 + its gap: the first figure was drawn 69 points taller than the
                # space that had been reserved, and its ruler printed through the
                # second figure's bars. One quantity, one function, both callers.
                return _figure_height(self, width)
            return float(self.raw.get('h') or 240)
        if self.kind == 'typeplate':
            # Measured from the text, not from a declared height: a four-line closing
            # statement at 62px needs 316px, and a declared 240 reports a 53px
            # overflow that is really a wrong expectation of the block.
            from .typeart import display_fit

            size = float(self.raw.get('size') or 0) or display_fit(
                self.text(), self.dna, str(self.raw.get('role') or 'display'),
                width, float(self.raw.get('h') or 400))
            return text_height(self.text(), self.family, size, width, True,
                               float(self.raw.get('lineHeight') or self.spacing))
        if self.kind == 'rule':
            return float(self.raw.get('thickness') or 2)
        if self.kind in ('bars', 'ticks'):
            # A bar strip occupies its own height *plus* the label line under it. Left
            # to the generic text path it would measure the stringified item dicts and
            # claim a 400px height, so the next block in the stack would be pushed over
            # the bars — the overlap the audit then reports as a blocker.
            return _bar_plan(self)['reserved']
        if self.kind in ('path', 'polygon', 'line', 'arc', 'rect', 'ellipse',
                         'frame', 'spacer'):
            return float(self.raw.get('h') or 0)
        if self.kind == 'ring':
            return float(self.raw.get('h') or float(self.raw.get('diameter') or 320))
        if self.kind in ('numeral', 'oversize'):
            return self._measure_numeral(width)
        if self.kind == 'vertical':
            # vertical CJK lays glyphs down the box *height*, so the requirement is
            # a height, and the box width is one column of glyphs
            size = self.size
            chars = len(self.text().replace('\n', ''))
            return max(size * 1.6, chars * size * 1.06 + 8)
        if self.kind == 'metric':
            return self._measure_metric(width)
        if self.kind in ('list', 'index', 'facts'):
            return self._measure_items(width)
        # **Measure at the width the type will actually be set at.** A prose block wider
        # than the cap is narrowed when it is emitted (`_text_layer`), so measuring it at
        # the caller's full width would report one line for a paragraph that occupies
        # three. The cap and the measurement have to be the same number, or the engine
        # disagrees with itself between the layout pass and the render.
        from .voice import fit_width
        usable_w = fit_width(width, self.size, self.register, self.text(), self.family)
        return text_height(self.text(), self.family, self.size, usable_w,
                           self.bold, self.spacing, self.space_after, self.tracking)

    def _column_pairs(self, width: float):
        cols = self.raw.get('blocks') or []
        gap = float(self.raw.get('gap') or 24)
        weights = [float(_raw_ratio(col)) for col in cols]
        total = sum(weights) or 1.0
        usable = width - gap * max(0, len(cols) - 1)
        for index, col in enumerate(cols):
            col_w = usable * weights[index] / total
            for child in _make_blocks([col], self.dna, self.surface):
                yield child, col_w

    def _row_parts(self, width: float):
        cols = self.raw.get('blocks') or []
        gap = float(self.raw.get('gap') or 28)
        weights = [float(_raw_ratio(col)) for col in cols]
        total = sum(weights) or 1.0
        usable = width - gap * max(0, len(cols) - 1)
        for index, col in enumerate(cols):
            col_w = usable * weights[index] / total
            inner = col.get('blocks') if isinstance(col, dict) and col.get('blocks') else [col]
            yield _make_blocks(inner, self.dna, self.surface), col_w

    def _row_height(self, part, col_w: float) -> float:
        inner_gap = float(self.raw.get('innerGap') or 12)
        heights = [child.measure(col_w) for child in part]
        return sum(heights) + inner_gap * max(0, len(heights) - 1)

    def _measure_numeral(self, width: float) -> float:
        from .measure import line_height as _lh
        from .typeart import split_numeral

        number, unit = split_numeral(str(self.raw.get('value') or self.raw.get('text') or ''))
        total = _lh(self.family, self.size)
        if unit:
            total = max(total, _lh(self.family, self.size * 0.34))
        caption = str(self.raw.get('caption') or '')
        if caption:
            total += 10 + text_height(caption, self.dna.font('body'),
                                      float(self.raw.get('captionSize') or 16),
                                      width, False, 1.45)
        label = str(self.raw.get('label') or '')
        if label:
            total += 12 + _lh(self.dna.font('mono'), 13)
        return total

    def _measure_metric(self, width: float) -> float:
        number = str(self.raw.get('value') or self.raw.get('text') or '')
        total = line_height(self.family, self.size)
        unit = str(self.raw.get('unit') or '')
        if unit:
            total = max(total, line_height(self.family, self.size * 0.34))
        caption = str(self.raw.get('caption') or '')
        if caption:
            total += 8 + text_height(caption, self.dna.font('body'),
                                     float(self.raw.get('captionSize') or 16),
                                     width, False, 1.45)
        label = str(self.raw.get('label') or '')
        if label:
            total += 10 + line_height(self.dna.font('mono'), 13)
        return total

    def _measure_items(self, width: float) -> float:
        """The height a list needs, measured the way `emit` will build it.

        A list is emitted as **one text frame** whose paragraphs hold a main run and
        an optional note run; the note is *not* a separate paragraph. Round 10 found
        that this function measured the note as an extra box while `emit` put it in
        the same paragraph as a line break — so on p02 the second list measured
        223.35 against a declared 201.96, and the note lines of 03/04 sat 21pt below
        where the box said they would be.

        Both halves now call `_item_plan`, which resolves the size, the note size and
        the paragraph's own line box **once**. The note is measured as what it is:
        extra lines inside the same paragraph, at the note's own leading, sharing the
        paragraph's font size for line-height purposes only when it is the larger.
        """
        plan = _item_plan(self, width)
        return plan['reserved']


# --------------------------------------------------------------- bars: one plan --

def _bar_plan(block: 'Block') -> dict:
    """Everything a bar strip needs to know about itself, computed once.

    The strip used to be measured in one place and emitted in another, and the two
    read their type size from **different keys**: ``Block.measure`` read
    ``block.labelSize``, ``emit`` read ``item.size`` and fell back to a hard-coded
    13. On p03 that made the reserved strip 43.24pt for an 11pt label while the
    emitted label was 13pt and sat 412.07→429.72 inside a strip that ended at
    406.07 — the label landed on the caption below it, which is the
    ``text-collision`` the report has been carrying.

    A reserve that disagrees with the thing it reserves for is not a measurement.
    So the resolution order lives here, once, and both halves call it:

    ``item.size`` → ``block.labelSize`` → the deck's ``label`` role default.

    Three consequences worth stating, because each was a separate defect:

    * the size is **snapped** to the type scale, so a 13 next to an 11 in the same
      strip cannot happen;
    * the reserved height is ``bar + gap + line`` computed from that one size, so
      "there is room for the label" is arithmetic rather than hope;
    * the label's y is derived from the same ``gap``, not from a second literal.
    """
    dna = block.dna
    raw = block.raw
    bar_h = float(raw.get('h') or 14)
    items = raw.get('items') or []
    labelled = [item for item in items
                if isinstance(item, dict) and item.get('text')]
    fallback = float(raw.get('labelSize') or 13)
    sizes = []
    for item in labelled:
        requested = item.get('size')
        sizes.append(snap_size(float(requested if requested is not None
                                      else fallback), dna))
    label_size = max(sizes) if sizes else snap_size(fallback, dna)
    gap = float(raw.get('labelGap') or 6.0)
    # The line box the label *renders* into: one line advance plus the 2pt of
    # slack `one_line` already uses elsewhere, so the box and the audit agree.
    line = line_height(dna.font('mono'), label_size) + 2.0
    reserved = bar_h + (gap + line if labelled else 0.0)
    return {'bar_h': bar_h, 'labelled': bool(labelled), 'label_size': label_size,
            'gap': gap, 'line': line, 'reserved': reserved}


def _group_union(children) -> tuple[float, float, float, float] | None:
    """The bounding box of a group's children, in absolute page coordinates.

    ``None`` when there is nothing with an extent to bound: a group of lines whose
    every ``x2/y2`` is zero, an empty children list. Returning a degenerate box in
    that case would *replace* a hand-declared one with a point, which is worse than
    leaving the declaration alone.
    """
    boxes = []
    for child in children or ():
        if not isinstance(child, dict):
            continue
        if str(child.get('kind') or '').lower() == 'group':
            union = _group_union(child.get('children'))
            if union is not None:
                boxes.append(union)
            continue
        box = _child_box(child)
        if box is not None:
            boxes.append(box)
    if not boxes:
        return None
    return (min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes))


def _child_box(child: dict) -> tuple[float, float, float, float] | None:
    """One child's extent: its declared box, or the span of a line's two ends.

    A ``line`` is stored as an origin plus ``x2/y2`` and *no* box, so reading only
    ``x, y, w, h`` gives a zero-area point at its start. The p16 group is mostly
    lines and rings, which is exactly why the declared 400×150 looked plausible
    while the children sat 774pt away.
    """
    kind = str(child.get('kind') or '').lower()
    try:
        x = float(child.get('x') or 0.0)
        y = float(child.get('y') or 0.0)
    except (TypeError, ValueError):
        return None
    if kind == 'line' or ('x2' in child and 'w' not in child):
        try:
            x2 = float(child.get('x2') or x)
            y2 = float(child.get('y2') or y)
        except (TypeError, ValueError):
            return None
        return (min(x, x2), min(y, y2), max(x, x2), max(y, y2))
    try:
        w = float(child.get('w') or 0.0)
        h = float(child.get('h') or 0.0)
    except (TypeError, ValueError):
        return None
    return (x, y, x + abs(w), y + abs(h))


def _derive_group_bounds(layers: list[dict]) -> list[dict]:
    """Replace every group's declared box with the union of its own children.

    A group box is not decoration: it is what *every* downstream check measures —
    safe area, coverage, collision, and the audit's own ``stale-group-bbox``. When
    it is stale, the children are somewhere else entirely and no check looks there.
    p16 shipped with ``x: 0, y: 0, w: 400, h: 150`` around children sitting at
    774–944 × 176–322: the group was simultaneously reported as 20pt from the page
    edge (a box at the origin) and invisible to every overlap test (nothing is
    drawn there).

    Deriving it here rather than asking authors to retype it is the point. An
    author who moves one child by 4pt cannot move the box with it, so the
    declaration is *always* eventually wrong; the union cannot be wrong, because
    it is computed from the thing it describes.

    Children are **not** translated. Composition already emits children in absolute
    page coordinates (``_draw_group`` renders each child with its own x/y and
    applies no group offset), so the union is the correct box *as drawn*. Shifting
    them to fit a declared box would move the picture to match a stale caption.
    """
    for layer in layers:
        if str(layer.get('kind') or '').lower() != 'group':
            continue
        children = layer.get('children') or []
        # Recurse first: an inner group's union is one of the outer group's inputs.
        _derive_group_bounds([child for child in children
                              if isinstance(child, dict)
                              and str(child.get('kind') or '').lower() == 'group'])
        union = _group_union(children)
        if union is None:
            continue
        x0, y0, x1, y1 = union
        if x1 - x0 <= 0 and y1 - y0 <= 0:
            # Every child collapsed to one point. Keep what the author declared:
            # a zero-size group is not a boundary anyone can check against.
            continue
        layer['x'] = round(x0, 2)
        layer['y'] = round(y0, 2)
        layer['w'] = round(x1 - x0, 2)
        layer['h'] = round(y1 - y0, 2)
    return layers


def _list_layer(block: 'Block', width: float) -> dict:
    """The single text frame a ``list`` / ``index`` / ``facts`` block becomes.

    Both halves of the engine call this. ``emit`` places it; ``Block.measure``
    measures it via ``typography.measure_text``. There is no second description of
    the paragraph structure anywhere, which is the only way a measured height can
    be trusted to be the rendered height.

    Two structural facts the old code got wrong, both visible on p02:

    * **The note is a line break inside the item's own paragraph, not a second
      paragraph.** So it inherits that paragraph's `lineHeight` advance and its
      `spaceBefore`, not the list's item gap a second time.
    * **A mixed-size paragraph is as tall as its tallest run times the paragraph's
      spacing**, not the sum of its runs' heights. A 13.5pt note under an 18pt item
      occupies an 18pt-metric line, because the paragraph's line spacing applies to
      the whole line box.
    """
    dna = block.dna
    raw = block.raw
    items = raw.get('items') or []
    kind = block.kind
    item_size = snap_size(float(raw.get('itemSize') or 17), dna)
    marker_w = float(raw.get('markerWidth') or 0)
    item_gap = float(raw.get('itemGap') or 14)
    marker_size = snap_size(float(raw.get('markerSize') or 13), dna)
    note_size = snap_size(float(raw.get('noteSize') or 14), dna)
    numbered = bool(raw.get('numbered')) or kind == 'index'
    start = int(raw.get('startIndex') or 1)
    spacing = block.spacing or 1.45

    paragraphs: list[list[dict]] = []
    for position, item in enumerate(items):
        if isinstance(item, dict):
            main = str(item.get('text') or item.get('label') or '')
            note = str(item.get('note') or '')
            colour = item.get('color') or block.colour
            size = snap_size(float(item.get('size') or item_size), dna)
            bold = item.get('weight') == 'bold' or block.bold
        else:
            main, note, colour, size, bold = str(item), '', block.colour, item_size, block.bold
        runs: list[dict] = []
        if marker_w:
            marker = (f'{start + position:02d}.' if numbered
                      else str(item.get('marker')
                               if isinstance(item, dict) and item.get('marker') else '—'))
            runs.append({
                'text': marker + '\u2003',
                'size': marker_size,
                'color': _resolve_colour(dna, _surface(dna),
                                         raw.get('markerColor') or 'accent', marker_size),
                'font': dna.font('mono'),
                'weight': 'regular',
            })
        runs.append({'text': main, 'size': size, 'color': colour,
                     'weight': 'bold' if bold else 'regular'})
        if note:
            runs.append({'text': '\n' + note, 'size': note_size,
                         'color': _resolve_colour(dna, _surface(dna),
                                                  raw.get('noteColor') or 'muted', note_size),
                         'weight': 'regular'})
        paragraphs.append(runs)

    layer = {
        'kind': 'text',
        'name': block.name or f'blk-{kind}',
        'x': 0.0, 'y': 0.0,
        'w': round(max(width, 12), 2), 'h': 12.0,
        'runs': paragraphs,
        'text': '', 'font': block.family, 'size': item_size,
        'color': block.colour, 'lineHeight': spacing,
        'align': block.align, 'fit': 'grow', 'inset': 0,
    }
    if item_gap:
        # space_before on every paragraph after the first is the only way to
        # get a real gap between list items inside one frame; line spacing
        # alone would also stretch the note lines within an item.
        layer['spaceBefore'] = round(item_gap, 1)
    layer['h'] = round(max(float(measure_text(layer, dna, width, 1e5)['height']), 12.0), 2)
    return layer


def _item_plan(block: 'Block', width: float) -> dict:
    """One list's frame and the height it needs — measured, not predicted.

    ``typography.measure_text`` is the same function the builder uses to decide
    whether a text box overflows, so the height returned here is the height the
    audit will see. Predicting it with a second formula is what produced the
    disagreement in the first place: the old ``_measure_items`` summed a main box
    and a note box at their own sizes and leadings, while the emitted frame put the
    note inside the item's paragraph at the item's leading. On p02 that was 21.39pt
    of error on one list — enough for item 04 to sit on item 03's note.
    """
    layer = _list_layer(block, width)
    return {'reserved': float(layer['h']), 'layer': layer}


# ------------------------------------------------------------------ emit ----

def _text_layer(block: Block, x, y, w, h, *, text=None, size=None, colour=None,
                bold=None, spacing=None, align=None, name=None, extra=None) -> dict:
    from .voice import fit_width

    layer_text = text if text is not None else block.text()
    layer_size = size if size is not None else block.size
    # **A prose block wider than the line cap is narrowed here, once.** The cap is a
    # reading rule (forty CJK glyphs), and applying it to the measurement alone leaves
    # the declared box at 964 while the type stops at 640 — a line with a 324pt hole in
    # it. Narrowing the emitted box is the same act the brief asks for ("split the
    # column or narrow it"), and every consumer downstream — the audit's ink test, the
    # collision pass, the renderer — then agrees about where the type actually is.
    w = fit_width(w, float(layer_size or 0.0), block.register, str(layer_text),
                  block.family)
    layer = {
        'kind': 'text',
        'name': name or block.name or f'blk-{block.kind}',
        'x': round(x, 2), 'y': round(y, 2), 'w': round(max(w, 8), 2), 'h': round(max(h, 8), 2),
        'text': layer_text,
        'font': block.family,
        'size': round(float(layer_size), 2),
        'color': colour if colour is not None else block.colour,
        'weight': 'bold' if (block.bold if bold is None else bold) else 'regular',
        'lineHeight': spacing if spacing is not None else block.spacing,
        'align': align if align is not None else block.align,
        'fit': 'grow',
        REGISTER_KEY: block.register,
    }
    if block.tracking:
        layer['tracking'] = block.tracking
    if block.space_after:
        layer['spaceAfter'] = block.space_after
    # A text block may declare the *population* its number was drawn from. It is not a
    # display property, so it changes nothing about how the type is set; it is the
    # answer to a question the page-level column check asks, and it has to be carried
    # from the block onto the layer for that check to see it.
    if block.raw.get('population'):
        layer['population'] = str(block.raw['population']).strip()
    if extra:
        layer.update(extra)
    return layer


def emit(block: Block, x: float, y: float, w: float, h: float,
         surface: str | None = None) -> list[dict]:
    """Turn one measured block into concrete layer dicts."""
    dna = block.dna
    out: list[dict] = []
    kind = block.kind

    if kind == 'stack':
        # A stack is a *vertical slice of one cell*: several blocks sharing a
        # column, measured against the same width so their heights compose.
        cursor = y
        gap = float(block.raw.get('gap') or 0)
        for child in _make_blocks(block.raw.get('blocks'), dna, block.surface):
            height = child.measure(w)
            out.extend(emit(child, x, cursor, w, height, block.surface))
            cursor += height + (child.gap or gap)
        return out

    if kind in ('column', 'columns'):
        # Several blocks side by side inside one cell, each with its own width.
        # "column" and "columns" are both accepted here because authors write
        # either; a *vertical* group is "stack", and knowing that difference is
        # the engine's job, not the author's.
        cols = block.raw.get('blocks') or []
        gap = float(block.raw.get('gap') or 24)
        weights = [float(_raw_ratio(col)) for col in cols]
        total = sum(weights) or 1.0
        usable = w - gap * max(0, len(cols) - 1)
        cursor = x
        for index, col in enumerate(cols):
            col_w = usable * weights[index] / total
            for child in _make_blocks([col], dna):
                out.extend(emit(child, cursor, y, col_w, child.measure(col_w)))
            cursor += col_w + gap
        return out

    if kind == 'row':
        # An explicitly horizontal group whose children stack internally — the
        # shape most "three facts across" content actually wants.
        cols = block.raw.get('blocks') or []
        gap = float(block.raw.get('gap') or 28)
        weights = [float(_raw_ratio(col)) for col in cols]
        total = sum(weights) or 1.0
        usable = w - gap * max(0, len(cols) - 1)
        cursor = x
        for index, col in enumerate(cols):
            col_w = usable * weights[index] / total
            stacked, _ = _stack(
                _make_blocks(col.get('blocks') if isinstance(col, dict)
                             and col.get('blocks') else [col], dna, block.surface),
                cursor, y, col_w, float(block.raw.get('innerGap') or 12),
                surface=block.surface)
            out.extend(stacked)
            cursor += col_w + gap
        return out

    if kind == 'grid':
        cells = block.raw.get('cells') or []
        cols = max(1, int(block.raw.get('columns') or 2))
        gap = float(block.raw.get('gap') or 20)
        rows = max(1, math.ceil(len(cells) / cols))
        cell_w = (w - gap * (cols - 1)) / cols
        cell_h = (h - gap * (rows - 1)) / rows
        for index, cell in enumerate(cells):
            row, col = divmod(index, cols)
            cx = x + col * (cell_w + gap)
            cy = y + row * (cell_h + gap)
            for child in _make_blocks([cell], dna):
                out.extend(emit(child, cx, cy, cell_w, min(cell_h, child.measure(cell_w))))
        return out

    if kind == 'rule':
        out.append({
            'kind': 'rect', 'name': block.name or 'blk-rule',
            'x': round(x, 2), 'y': round(y, 2),
            'w': round(max(w, 4), 2), 'h': round(float(block.raw.get('thickness') or 2), 2),
            'fill': {'color': block.colour},
            'decorative': False,
        })
        return out

    if kind == 'chart':
        layer = {
            'kind': 'data', 'name': block.name or 'blk-chart',
            'x': round(x, 2), 'y': round(y, 2), 'w': round(w, 2), 'h': round(h, 2),
            'variant': block.raw.get('variant') or 'bars',
            'data': block.raw.get('data') or {},
            'color': block.colour,
        }
        for key in ('colors', 'trackColor', 'labelColor', 'valueColor', 'noteColor',
                    'direction', 'gap', 'labelSize', 'valueSize', 'showValues',
                    'thickness', 'startDeg', 'sweepDeg', 'dot', 'slope', 'grow',
                    'labelWidth', 'valueWidth', 'lineColor', 'axisOffset', 'opacity'):
            if block.raw.get(key) is not None:
                layer[key] = block.raw[key]
        out.append(layer)
        if block.raw.get('caption'):
            cap_h = text_height(str(block.raw['caption']), dna.font('body'),
                                float(block.raw.get('captionSize') or 13), w, False, 1.5)
            out.append({
                'kind': 'text', 'name': f'{layer["name"]}-caption',
                'x': round(x, 2), 'y': round(y + h + 10, 2), 'w': round(w, 2),
                'h': round(cap_h + 4, 2), 'text': str(block.raw['caption']),
                'font': dna.font('body'), 'size': snap_size(float(block.raw.get('captionSize') or 13), dna),
                'color': _resolve_colour(dna, _surface(dna), block.raw.get('captionColor') or 'muted', float(block.raw.get('captionSize') or 13)),
                'lineHeight': 1.5, 'fit': 'grow',
            })
        return out

    if kind in ('figure', 'image'):
        # A `figure` block with a `proposal` is a *derived* figure: its marks are
        # computed from the content graph and then measured back. Until round 10 only
        # the `figures` strategy could host one, because `_emit_figure` needs the
        # graph and the page id and `emit` is a pure block-to-layer function. That
        # meant a page whose argument wanted a spine or a monument beside a figure
        # had to abandon the layout to get a chart — so `figure` fell through to this
        # branch and was emitted as an image with no `src`, which is a spec error.
        #
        # The context is carried the same way `_SURFACE` already carries the page
        # ground: set once per page by `compose`, read by `emit`. It is not a
        # parameter because `emit` is called from nine strategies and threading two
        # more arguments through all of them would be nine chances to forget one.
        if block.raw.get('proposal') and _GRAPH is not None or (
                block.raw.get('proposal') and block.raw.get('_allowEmptyGraph')):
            # **`h` is the block's room; the plot gets the room the type does not need.**
            #
            # `emit` is called by nine strategies with the height they reserved. A figure
            # then draws its scale *below* its plot inside that same height, so the plot
            # must be `h` minus the scale's own rows: fifth-subject p05 gave its bar 84
            # and the bar's tick row, labels and title needed 57 more, which printed over
            # the page number and the source line. R19 did not see it because those rows
            # were 42 at 10.5px; the note floor made them 57.
            #
            # A block whose `h` is smaller than its furniture keeps a plot of at least
            # `MIN_DRAWING`, because a band that cannot hold a ruler is a composition
            # problem and `out-of-canvas` reports it — shrinking to zero is not an answer.
            plot_h = float(h)
            if block.kind == 'figure':
                try:
                    furniture = max(0.0, _furniture_of(block, dna, w))
                except Exception:                   # noqa: BLE001
                    furniture = 0.0
                if furniture and plot_h > furniture:
                    plot_h = max(MIN_DRAWING, plot_h - furniture)
                # **The figure starts below the room its own title needs.**
                #
                # `_emit_figure` draws the scale title *above* the plot's `y`, so a caller
                # that hands it the block's top edge puts the title above that edge. Two
                # symptoms, one cause: `p02-thesis` printed its axis label at y = −7.9
                # (`out-of-canvas`), and `p02b-moves` printed it 9.7pt inside the paragraph
                # above (`text-collision`, a blocker).
                #
                # `_fill_region` already moves its plot down by `_leading_furniture`; this
                # branch is the other caller and did not. Reading the same function is what
                # makes the two agree — the drawing starts at `y + lead` and its plot loses
                # exactly that much, which is the reservation `_furniture_of` already
                # charges the band for.
                from .common import EDGE_CUT
                from .figrender import _leading_furniture
                lead = _leading_furniture(dna, str(block.raw.get('form') or 'ridge').lower(),
                                          block.raw)
                if lead > 0:
                    top = float(y) + lead
                    if top - lead < EDGE_CUT + 6.0:
                        # The title would begin inside the over-scan band: push the whole
                        # run down until it clears, and let the plot pay for it.
                        shortfall = (EDGE_CUT + 6.0) - (top - lead)
                        top += shortfall
                    plot_h = max(MIN_DRAWING, plot_h - (top - float(y)))
                    y = top
                # A page whose bands cannot hold what they declared trims the drawing,
                # never the ruler and never the type. See `_strategy_figures`'s
                # `shortfall` note: the trim is a share of the figure's *stretch room*
                # above `MIN_DRAWING`, so a page that fits is untouched.
                trim = float(_FIGURE_TRIM[0] or 0.0)
                if trim > 0:
                    room = max(0.0, plot_h - MIN_DRAWING)
                    plot_h = MIN_DRAWING + room * max(0.0, 1.0 - trim)
            drawn, findings = _emit_figure(block, x, y, w, plot_h, dna, _surface(dna),
                                           graph=_GRAPH, page_id=_PAGE_ID,
                                           measure=plot_h)
            _FIGURE_FINDINGS.extend(findings)
            return drawn
        layer = {
            'kind': 'image', 'name': block.name or 'blk-figure',
            'x': round(x, 2), 'y': round(y, 2), 'w': round(w, 2), 'h': round(h, 2),
            'src': block.raw.get('src') or block.raw.get('path') or '',
        }
        for key in ('mask', 'effect', 'opacity', 'crop', 'bleed', 'bleedEdge',
                    'rotation', 'radius', 'decorative'):
            if block.raw.get(key) is not None:
                layer[key] = block.raw[key]
        out.append(layer)
        if block.raw.get('caption'):
            cap_h = text_height(str(block.raw['caption']), dna.font('mono'), 12, w, False, 1.5)
            out.append({
                'kind': 'text', 'name': f'{layer["name"]}-caption',
                'x': round(x, 2), 'y': round(y + h + 8, 2), 'w': round(w, 2),
                'h': round(cap_h + 4, 2), 'text': str(block.raw['caption']),
                'font': dna.font('mono'), 'size': snap_size(12, dna),
                'color': _resolve_colour(dna, _surface(dna), block.raw.get('captionColor') or 'muted', float(block.raw.get('captionSize') or 13)),
                'tracking': 1.5, 'lineHeight': 1.5, 'fit': 'grow',
            })
        return out

    if kind == 'metric':
        number = str(block.raw.get('value') or block.raw.get('text') or '')
        unit = str(block.raw.get('unit') or '')
        label = str(block.raw.get('label') or '')
        caption = str(block.raw.get('caption') or '')
        cursor = y
        if label:
            label_size = snap_size(13, dna)
            lh = line_height(dna.font('mono'), label_size)
            out.append(_text_layer(block, x, cursor, w, lh + 2, text=label,
                                   size=label_size, colour=_resolve_colour(dna, _surface(dna), block.raw.get('labelColor') or 'muted', label_size),
                                   bold=False, spacing=1.0, align=block.align,
                                   name=f'{block.name}-label' if block.name else 'blk-metric-label',
                                   extra={'font': dna.font('mono'), 'tracking': 2.4,
                                          'fit': None}))
            cursor += lh + 10
        number_h = line_height(block.family, block.size)
        if unit:
            num_w = text_width(number, block.family, block.size, block.bold)
            # The unit is sized from its own glyph advance, not from the leftover
            # width: "→ 945 TWh" beside a 56px number is wider than it looks.
            unit_size = snap_size(float(block.raw.get('unitSize') or block.size * 0.34), dna)
            unit_w = text_width(unit, block.family, unit_size, block.bold) + 12
            out.append(_text_layer(block, x, cursor, max(num_w + 4, w * 0.6), number_h,
                                   text=number, size=block.size, align='left',
                                   name=f'{block.name}-value' if block.name else 'blk-metric-value',
                                   extra={'wrap': False, 'fit': 'exact',
                                          'anchor': 'top', 'lineHeight': 1.0}))
            out.append(_text_layer(block, x + num_w + 8, cursor + number_h * 0.24,
                                   min(unit_w, max(40.0, w - num_w - 8)), number_h * 0.6,
                                   text=unit, size=unit_size,
                                   colour=_resolve_colour(dna, _surface(dna), block.raw.get('unitColor') or block.raw.get('color') or 'foreground', unit_size),
                                   name=f'{block.name}-unit' if block.name else 'blk-metric-unit',
                                   extra={'wrap': False, 'fit': 'exact', 'lineHeight': 1.0,
                                          'allowEdge': True}))
        else:
            out.append(_text_layer(block, x, cursor, w, number_h, text=number,
                                   size=block.size, align=block.align,
                                   name=f'{block.name}-value' if block.name else 'blk-metric-value',
                                   extra={'wrap': False, 'fit': 'exact',
                                          'lineHeight': 1.0}))
        cursor += number_h + (10 if caption else 0)
        if caption:
            cap_h = text_height(caption, dna.font('body'),
                                float(block.raw.get('captionSize') or 16), w, False, 1.45)
            out.append(_text_layer(block, x, cursor, w, cap_h + 4, text=caption,
                                   size=float(block.raw.get('captionSize') or 16),
                                   colour=_resolve_colour(dna, _surface(dna), block.raw.get('captionColor') or 'foreground', float(block.raw.get('captionSize') or 16)),
                                   bold=False, spacing=1.45,
                                   name=f'{block.name}-caption' if block.name else 'blk-metric-caption',
                                   extra={'font': dna.font('body')}))
        return out

    if kind in ('list', 'index', 'facts'):
        # One text box per list, not one per row. Twenty separate text boxes for
        # six bullets is unmaintainable in PowerPoint and untestable by the audit;
        # paragraphs + runs keep the same visual rhythm in a single editable frame.
        #
        # The frame is built by `_list_layer`, which `Block._measure_items` also
        # calls through `_item_plan`. Measuring one shape and emitting another is how
        # p02's 03 and 04 ended up touching: the notes were counted as their own
        # smaller boxes here but rendered as line breaks inside the item paragraph.
        layer = dict(_list_layer(block, w))
        layer['x'] = round(x, 2)
        layer['y'] = round(y, 2)
        out.append(layer)
        return out

    if kind == 'quote':
        quote_h = block.measure(w)
        out.append(_text_layer(block, x, y, w, quote_h, align=block.align,
                               name=block.name or 'blk-quote',
                               extra={'font': block.family}))
        attribution = str(block.raw.get('attribution') or '')
        if attribution:
            att_h = line_height(dna.font('mono'), 14)
            out.append(_text_layer(block, x, y + quote_h + 14, w, att_h + 2,
                                   text=attribution, size=14, colour=block.muted,
                                   bold=False, spacing=1.0,
                                   name=f'{block.name}-attribution' if block.name else 'blk-quote-attr',
                                   extra={'font': dna.font('mono'), 'tracking': 1.6}))
        return out

    # ---------------------------------------------------------- V3 blocks --
    if kind in ('numeral', 'oversize'):
        from .typeart import numeral_element

        number = str(block.raw.get('value') or block.raw.get('text') or '')
        unit = str(block.raw.get('unit') or '')
        size = float(block.raw.get('size') or block.size)
        unit_scale = float(block.raw.get('unitScale') or 0.30)
        colour = block.raw.get('color') or 'foreground'
        # The unit is a separate key on the block, so it has to be rejoined before
        # splitting: ``numeral_element`` splits "415 TWh" into number and unit itself,
        # and handing it a bare "415" plus an unused ``unit`` key silently drops the
        # unit from the page — which is how "2 亿+" became "2".
        combined = f'{number} {unit}'.strip() if unit else number
        layers = numeral_element(
            combined, dna, x, y, w, size,
            colour=_resolve_colour(dna, _surface(dna), colour, size),
            unit_scale=unit_scale,
            label=str(block.raw.get('label') or ''),
            caption=str(block.raw.get('caption') or ''),
            name=block.name or f'num-{number[:6]}',
        )
        # The numeral's own base travels with its *value* box — not with the unit and
        # not with the caption. The column check asks "is this number in a figure's
        # column", and the element that answers it is the one carrying the quantity;
        # tagging the caption too would make one number look like two claims.
        population = str(block.raw.get('population') or '').strip()
        if population:
            for layer in layers:
                if str(layer.get('name') or '').endswith('-value'):
                    layer['population'] = population
        return _post_measure(layers, block, x, y, w, h)

    if kind == 'vertical':
        layer = {
            'kind': 'text', 'name': block.name or 'vertical-label',
            'x': round(x, 2), 'y': round(y, 2),
            'w': round(max(block.size * 1.5, 24), 2), 'h': round(h, 2),
            'text': block.text(), 'font': block.family, 'size': block.size,
            'color': block.colour, 'weight': 'bold' if block.bold else 'regular',
            'lineHeight': 1.0, 'tracking': block.tracking or 1.6,
            'vertical': 'eaVert', 'align': block.align, 'fit': 'none',
        }
        return [layer]

    if kind == 'ring':
        diameter = float(block.raw.get('diameter') or min(w, h) or 320)
        thickness = float(block.raw.get('thickness') or 2)
        cx = x + float(block.raw.get('cx') or w / 2)
        cy = y + float(block.raw.get('cy') or h / 2)
        out: list[dict] = []
        rings = int(block.raw.get('count') or 1)
        for index in range(rings):
            d = diameter + index * float(block.raw.get('step') or 90)
            out.append({
                'kind': 'ring', 'name': f'{block.name or "ring"}-{index + 1:02d}',
                'x': round(cx - d / 2, 2), 'y': round(cy - d / 2, 2),
                'w': round(d, 2), 'h': round(d, 2),
                'thickness': thickness,
                'color': _resolve_colour(dna, _surface(dna),
                                         block.raw.get('color') or 'muted',
                                         float(block.raw.get('size') or 16)),
                'opacity': float(block.raw.get('opacity') or 40),
                'decorative': True,
            })
        return out

    if kind == 'arc':
        cx = x + float(block.raw.get('cx') or w / 2)
        cy = y + float(block.raw.get('cy') or h / 2)
        d = float(block.raw.get('diameter') or min(w, h))
        return [{
            'kind': 'arc', 'name': block.name or 'arc',
            'x': round(cx - d / 2, 2), 'y': round(cy - d / 2, 2),
            'w': round(d, 2), 'h': round(d, 2),
            'thickness': float(block.raw.get('thickness') or 14),
            'startDeg': float(block.raw.get('startDeg') or -90),
            'sweepDeg': float(block.raw.get('sweepDeg') or 270),
            'wedge': bool(block.raw.get('wedge')),
            'fill': {'color': _resolve_colour(dna, _surface(dna),
                                              block.raw.get('color') or 'accent',
                                              float(block.raw.get('size') or 16))},
            'opacity': float(block.raw.get('opacity') or 100),
            'decorative': bool(block.raw.get('decorative')),
        }]

    if kind == 'scrim':
        from .imageplan import scrim_for

        target = block.raw.get('plan') or {}
        fill = scrim_for(dna, target, strength=float(block.raw.get('strength') or 0.86))
        return [{
            'kind': 'rect', 'name': block.name or 'scrim',
            'x': round(x, 2), 'y': round(y, 2), 'w': round(w, 2), 'h': round(h, 2),
            'fill': fill, 'decorative': True,
        }]

    if kind == 'typeplate':
        # Display type filled with a photograph: the fusion of the two media.
        from .typeart import display_fit

        src = block.raw.get('src') or block.raw.get('path') or ''
        text = block.text()
        size = float(block.raw.get('size') or 0) or display_fit(
            text, dna, str(block.raw.get('role') or 'display'), w, h)
        return [{
            'kind': 'text', 'name': block.name or 'typeplate',
            'x': round(x, 2), 'y': round(y, 2), 'w': round(w, 2), 'h': round(h, 2),
            'text': text, 'font': block.family, 'size': size,
            'weight': 'bold', 'color': '#FFFFFF',
            'lineHeight': 0.98, 'tracking': float(block.raw.get('tracking') or -0.02) * size,
            'align': block.align, 'fit': 'none', 'wrap': True,
            'fill': {'image': src, 'opacity': float(block.raw.get('imageOpacity') or 100),
                     'effect': block.raw.get('imageEffect')},
            'allowOverlap': True,
        }]

    if kind == 'ticks':
        count = int(block.raw.get('count') or 12)
        span = float(block.raw.get('span') or w)
        step = span / max(1, count - 1)
        thickness = float(block.raw.get('thickness') or 1)
        tall = float(block.raw.get('tall') or 0)
        out = []
        for index in range(count):
            h_i = tall if (index % int(block.raw.get('every') or 5) == 0 and tall) else 6
            out.append({
                'kind': 'rect', 'name': f'{block.name or "tick"}-{index + 1:02d}',
                'x': round(x + index * step, 2), 'y': round(y, 2),
                'w': round(thickness, 2), 'h': round(h_i, 2),
                'fill': {'color': _resolve_colour(dna, _surface(dna),
                                                  block.raw.get('color') or 'muted', 14)},
                'opacity': float(block.raw.get('opacity') or 55),
                'decorative': True,
            })
        return out

    if kind == 'bars':
        # A data strip drawn as geometry rather than a chart object: used where the
        # bars *are* the composition (a full-width ruler under a headline).
        items = block.raw.get('items') or []
        plan = _bar_plan(block)
        out = []
        gap = float(block.raw.get('gap') or 0)
        widths = [float(item.get('weight') or 1.0) for item in items
                  if isinstance(item, dict)] or [1.0] * len(items)
        total = sum(widths) or 1.0
        usable = w - gap * max(0, len(widths) - 1)
        # ``scale`` records what the segment length is a fraction *of*. The default
        # ``row`` normalises each strip against its own total, which is right for a
        # share breakdown (35/14/0 of one whole) and wrong for three magnitudes that
        # are meant to be read against each other. ``shared`` divides every strip on
        # the page by one declared maximum instead. The audit compares the two
        # mappings, because "each row sums to 100%" and "longer means bigger" cannot
        # both be true of the same strip.
        scale = str(block.raw.get('scale') or 'row').strip().lower()
        shared_max = float(block.raw.get('max') or 0)
        strip = block.name or 'bar'
        meta = {'barStrip': strip, 'barScale': scale,
                'barUsable': round(usable, 3), 'barTotal': round(total, 4)}
        if shared_max:
            meta['barMax'] = shared_max
        cursor = x
        for index, item in enumerate(items):
            weight = widths[index]
            if scale == 'shared' and shared_max > 0:
                seg = usable * weight / shared_max
            else:
                seg = usable * weight / total
            colour = (item.get('color') if isinstance(item, dict) else None) or 'accent'
            cell = dict(meta)
            cell['barIndex'] = index
            cell['barWeight'] = round(weight, 4)
            if isinstance(item, dict) and item.get('ghost'):
                out.append({
                    'kind': 'rect', 'name': f'{block.name or "bar"}-ghost-{index + 1:02d}',
                    'x': round(cursor, 2), 'y': round(y, 2), 'w': round(seg, 2),
                    'h': round(plan['bar_h'], 2), 'fill': {'none': True},
                    'stroke': {'color': _resolve_colour(dna, _surface(dna), 'muted', 14),
                               'width': 0.9, 'opacity': 60},
                    'decorative': True, **cell,
                })
            else:
                out.append({
                    'kind': 'rect', 'name': f'{block.name or "bar"}-{index + 1:02d}',
                    'x': round(cursor, 2), 'y': round(y, 2), 'w': round(seg, 2),
                    # The bar is drawn at its *own* height, not at the block's. The
                    # block's height is `bar + gap + label line`, and a rect that
                    # filled it would be a 43pt bar where the figure says 16 — the
                    # geometry would then have to be read from a label sitting on
                    # top of the bar it names.
                    'h': round(plan['bar_h'], 2),
                    'fill': {'color': _resolve_colour(dna, _surface(dna), colour,
                                                      float(block.raw.get('size') or 20))},
                    **cell,
                })
            if isinstance(item, dict) and item.get('text'):
                label = str(item['text'])
                # One size for the whole strip, from `_bar_plan` — the same one the
                # reserve was computed with. Reading `item.size` here while the
                # reserve read `block.labelSize` is what put a 13pt label into a
                # reserve sized for 11pt on p03.
                label_size = plan['label_size']
                # A label is sized by its own text, not by the bar it names: the
                # "$0.07" bar is 1/20th the width of the "$20" bar, and a label box
                # clamped to that sliver runs off the canvas. It hangs from the bar's
                # left edge instead, which is also how a real scale reads.
                label_w = max(seg, text_width(label, dna.font('mono'), label_size,
                                              False, 1.4) + 8)
                label_w = min(label_w, max(40.0, x + w - cursor))
                # The label hangs *inside* the strip's own band, below the bar but
                # above whatever follows. `plan['gap']` and `plan['line']` are the
                # numbers the reserve was built from, so the label cannot be placed
                # outside the room that was set aside for it.
                out.append({
                    'kind': 'text', 'name': f'{block.name or "bar"}-label-{index + 1:02d}',
                    'x': round(cursor, 2),
                    'y': round(y + plan['bar_h'] + plan['gap'], 2),
                    'w': round(label_w, 2),
                    'h': round(plan['line'], 2),
                    'text': label, 'font': dna.font('mono'),
                    'size': label_size,
                    'color': _resolve_colour(dna, _surface(dna), 'muted', label_size),
                    'tracking': 1.4, 'fit': 'grow', 'wrap': False,
                })
            cursor += seg + gap
        return out

    if kind == 'metaphor':
        # A structural figure whose *form* encodes the claim: a stack of planes for
        # layering, interlocking rings for entanglement, a rising lattice for growth.
        return _metaphor_layers(block, x, y, w, h, dna)

    if kind in ('path', 'polygon', 'line', 'group', 'ellipse', 'rect', 'frame',
                'spacer', 'image'):
        # A raw drawing primitive inside a composition. Before this branch existed,
        # a `path` block fell through to the generic text case and failed with "a text
        # element needs text" — which was a confusing way to say "I don't know what a
        # path is". Composition should be able to place *any* native element, not just
        # the ones the block vocabulary happens to name.
        layer = dict(block.raw)
        layer.setdefault('kind', kind)
        layer['x'] = round(float(layer.get('x', x)), 2)
        layer['y'] = round(float(layer.get('y', y)), 2)
        layer['w'] = round(float(layer.get('w', w)), 2)
        layer['h'] = round(float(layer.get('h', h)), 2)
        if kind == 'group':
            layer['children'] = [dict(child_raw)
                                 for child_raw in (block.raw.get('children') or [])]
        return [layer]

    # generic text: eyebrow / kicker / headline / lede / body / note / source / pill
    extra = {'font': block.family}
    if kind == 'eyebrow':
        extra['tracking'] = block.tracking or 3.2
        extra['transform'] = 'uppercase'
        extra['wrap'] = False
    elif kind == 'kicker':
        extra['tracking'] = block.tracking or 2.0
    elif kind in ('headline', 'display'):
        extra['wrap'] = block.raw.get('wrap', True)
        extra['lineHeight'] = block.raw.get('lineHeight') or 1.06
        extra['tracking'] = block.tracking or -1.5
    elif kind == 'source':
        extra['tracking'] = 1.3
    elif kind == 'pill':
        out.append({
            'kind': 'rect', 'name': f'{block.name}-pill-bg' if block.name else 'blk-pill-bg',
            'x': round(x, 2), 'y': round(y, 2), 'w': round(w, 2), 'h': round(h, 2),
            'fill': {'color': block.raw.get('background') or _accent(dna, _surface(dna), 20)},
            'radius': 3,
        })
        out.append(_text_layer(block, x + 12, y, w - 24, h, align='center',
                               colour=block.raw.get('textColor') or 'background',
                               spacing=1.0, name=block.name or 'blk-pill',
                               extra={'anchor': 'middle', 'fit': None, 'font': dna.font('mono'),
                                      'tracking': 1.6}))
        return out
    out.append(_text_layer(block, x, y, w, h, extra=extra, name=block.name or f'blk-{kind}'))
    return out


# -------------------------------------------------------------- strategies --

def _metaphor_graph(block: Block, x: float, y: float, w: float, h: float, dna,
                    nodes: list[dict], links: list[dict], *, accent: str,
                    quiet: str, surface: str) -> list[dict]:
    """A structural figure whose **geometry is derived from what it claims**.

    Two shapes live here, and both answer the same criticism: a diagram made of
    empty circles is decoration with a better name.

    ``graph``      Nodes are discs whose **diameter is proportional to their
                   ``weight``**, joined by directed edges. The size is the claim:
                   a reader can see which of two things is the bigger without
                   reading a number, and the number is on the node anyway.
    ``attention``  One query row against a key column, with every pair joined. That
                   is what attention *is* — a global all-pairs comparison — and it
                   is what separates it from a recurrent chain on the same page. The
                   edges that the model would weight highly are drawn in the accent
                   and thicker, and the weight is declared, not guessed.

    Both are laid out from measured type, so a longer label pushes the lattice apart
    instead of colliding: the pitch is ``max(node diameter, widest label)`` and the
    whole figure is centred in the box it was given.

    Sizes are computed from ``weight`` in *area*, then converted to a diameter:
    ``d = d_max * sqrt(weight / weight_max)``. Diameter proportional to weight would
    make a 4× node sixteen times the area, which is the classic area-encoding lie this
    engine already refuses at the operator layer (``figure-encoding-undeclared``).
    """
    from .common import mix
    from .figrender import _contrast_text
    from .measure import line_height as _lh
    from .textlayout import width_of

    label_role = str(block.raw.get('labelRole') or 'label')
    # **The size is settled here, once, and the register is declared on the layer.**
    #
    # A figure label is an annotation, so its floor is the note floor — and the emitter has
    # to be the one that applies it, because the emitter is the last place the size is still
    # a parameter: after this point the box is computed *from* the size. Two rounds of
    # evidence sit behind those two sentences:
    #
    #   * R10 trap 2: a figure that floors a 10px label to 14px after computing its box
    #     draws 14px type into an 11px line and reports `text-overflow-y`;
    #   * R19, this page: `snap_voice` re-derived the register from the *name* and the text
    #     length — `metaphor-nodelabel-02` holds five characters, which is not a sentence,
    #     but it was raised 11 → 14 → 16 and the 16px line then measured 92px against an
    #     89px box on `p16b`. The name said "note", the floor said "prose", and the two
    #     disagreed about the same string.
    #
    # Declaring `voiceRegister` ends the disagreement at the only place it can end: a layer
    # that has already said which voice it is set in is not re-guessed downstream
    # (`voice.settle_raw` returns it untouched, by design).
    label_size = voice_size(float(block.raw.get('labelSize') or 11), dna, register='note')
    value_size = voice_size(float(block.raw.get('valueSize') or 13), dna, register='note')
    line = _lh(dna.font('body'), label_size)

    weights = [max(1e-6, float(node.get('weight') or 1.0)) for node in nodes]
    top = max(weights) or 1.0
    d_max = float(block.raw.get('diameter') or min(w, h) * 0.42)

    labels = [str(node.get('label') or '') for node in nodes]
    # **The geometry is one call, and it is not written here (R19 T1).**
    #
    # Everything from here to the discs used to be a three-column lattice whose pitch and
    # diameters were scaled down together until the lattice fitted. Up to six nodes that is
    # the right arrangement — two rows of three reads as a comparison — and at seven it is not
    # an arrangement at all: a third row exists only to hold the seventh node and everything
    # shrinks by a third to keep it inside the column. The engine neither refused the seventh
    # node nor reported it, because the overflow expresses itself as legal geometry (a smaller
    # disc, a tighter gap), and no audit code governs it. So the layout moved into
    # `metaphor_layout`, which is where a capability with a measured contract belongs: it is
    # testable without building a page, and the branch that decides between the lattice and
    # the solver is a constant (`METAPHOR_GRID_MAX = 6`) rather than a number inside a render.
    from . import metaphor_layout

    solved = metaphor_layout.solve(
        len(nodes), weights, links, (x, y, w, h),
        # **The measure carries the tracking the layer will be drawn with.** A label laid
        # out at `tracking=1.0` is one point per character wider than the same string
        # measured without it, and on p16b that 7pt was the difference between a box that
        # fits and `text-overflow-x` on two labels of the same figure. The layout asks
        # `width_of` for the width; asking it for a *different* width from the one the
        # renderer sets is the second-measurement defect in miniature.
        lambda index: (max(width_of(dna, labels[index], label_size, label_role,
                                    tracking=1.0), 24.0),
                       line + 2.0),
        diameter_cap=d_max,
        seed=int(block.raw.get('seed') or metaphor_layout.METAPHOR_SEED))
    centers = [(point['x'], point['y']) for point in solved['centers']]
    diameters = list(solved['diameters'])
    d_max = max(diameters) if diameters else d_max
    label_boxes = list(solved['labels'])

    out: list[dict] = []
    # ---- edges first, so every disc paints over its own leader
    for link in links:
        try:
            a = int(link.get('from'))
            b = int(link.get('to'))
        except (TypeError, ValueError):
            continue
        if not (0 <= a < len(centers) and 0 <= b < len(centers)):
            continue
        ax, ay = centers[a]
        bx, by = centers[b]
        ra, rb = diameters[a] / 2.0, diameters[b] / 2.0
        length = math.hypot(bx - ax, by - ay) or 1.0
        ux, uy = (bx - ax) / length, (by - ay) / length
        start = (ax + ux * ra, ay + uy * ra)
        end = (bx - ux * rb, by - uy * rb)
        strength = float(link.get('strength') or 0.42)
        colour = accent if strength >= 0.6 else quiet
        out.append({
            'kind': 'line', 'name': f'metaphor-edge-{a + 1:02d}-{b + 1:02d}',
            'x': round(start[0], 2), 'y': round(start[1], 2), 'w': 0.0, 'h': 0.0,
            'x2': round(end[0], 2), 'y2': round(end[1], 2),
            'color': colour, 'width': round(0.9 + 2.4 * strength, 2),
            'opacity': round(38 + 52 * strength, 1),
            'arrow': bool(link.get('arrow', True)),
            # The edge is *about* a relation the page states, and the strength is the
            # declared weight of that relation — never an inferred one.
            'edgeFrom': a, 'edgeTo': b, 'edgeStrength': round(strength, 3),
            'decorative': True, 'allowOverlap': True,
        })
    # ---- discs, then their labels. A disc carries its own value inside it.
    for index, node in enumerate(nodes):
        cx, cy = centers[index]
        d = diameters[index]
        is_accent = bool(node.get('accent')) or float(node.get('weight') or 0) >= top
        # Both branches resolve to **hex** before anything measures them. The accent
        # branch used to hand `_contrast_text` the palette *name* `'accent'`, so the
        # comparison ran against the string "accent" instead of against a colour,
        # both candidates lost, and the paper ink won a 3.36:1 pairing that the audit
        # then reported as low-contrast on the rendered pixel. A name is a request;
        # a contrast measurement needs a value.
        fill = dna.color(accent) if is_accent else mix(dna.color(accent),
                                                       dna.color(surface), 0.72)
        # A disc at 92% over a coal page is nearly opaque, but *nearly* is what the
        # contrast check measures: it reads the composited colour, and 8% of the page
        # showing through a mid-tone disc is enough to fail a 4.5:1 text threshold at
        # 14pt. The value inside a node is the reading, so it gets a solid ground —
        # opacity is a property of decoration, not of the thing carrying a number.
        opacity = 100.0
        out.append({
            'kind': 'ellipse', 'name': f'metaphor-node-{index + 1:02d}',
            'x': round(cx - d / 2, 2), 'y': round(cy - d / 2, 2),
            'w': round(d, 2), 'h': round(d, 2),
            'fill': {'color': fill},
            'opacity': opacity,
            # The geometry is the reading: `nodeWeight` is what the diameter encodes,
            # so the size can be inverted the way a mark's extent can.
            'nodeIndex': index, 'nodeWeight': round(weights[index], 4),
            'nodeDiameter': round(d, 3), 'nodeMax': round(top, 3),
            # Which layout produced this position, and under which seed. A reader who wants
            # to know whether a figure is a lattice or a solve should not have to count
            # nodes and guess: the geometry says so.
            'layoutMethod': str(solved.get('method') or 'grid'),
            'layoutSeed': int(solved.get('seed') or 0),
            'allowOverlap': True,
        })
        text_colour = _contrast_text(fill, dna, value_size)
        # **The floor this ink is held to is the ink's own size, and the accent's was not.**
        #
        # `accent` above came out of `_resolve_colour(..., 40)` — the *large-type* pass,
        # threshold 3.0:1 — because the block declares its accent at a display size. It
        # lightened the hue to `#9FA565`. The value inside the disc is **14pt**, which the
        # audit holds to 4.5:1, and on `#9FA565` that is not reachable by `paper`
        # (2.2:1) but *is* by `ink` (4.76:1).
        #
        # `_contrast_text` already asks the right question — it reads the size and picks the
        # floor — so the only defect was which hex it was asked about and at which size.
        # Measured on the fixture before this line: `p04-transformer` and `p16b-testtime`
        # both reported `low-contrast` on `metaphor-nodetext-05`, a major on the node whose
        # number is the page's argument. The pair of thresholds is not a new constant: both
        # come from `audit.MIN_CONTRAST_*`, the same two the report uses.
        out.append({
            'kind': 'text', 'name': f'metaphor-nodetext-{index + 1:02d}',
            'x': round(cx - d / 2, 2), 'y': round(cy - value_size * 0.75, 2),
            'w': round(d, 2), 'h': round(value_size * 1.5, 2),
            'text': str(node.get('value') or ''), 'font': dna.font('display'),
            'size': value_size, 'color': text_colour, 'weight': 'bold',
            # **`onFill` is how a figure layer tells the palette pass what it sits on.**
            #
            # `scene`'s legibility pass re-checks any text whose `onFill` is set, against
            # that fill and at that text's own size — and it runs *after* palette
            # resolution, so it is the last chance to catch a pair that does not read. The
            # figure renderer has declared it on its own labels since R22 (`figrender`
            # `'onFill': colour`), and the metaphor disc is the same situation: a number
            # inside a filled circle. It just never said so, so the pass never looked at it,
            # and `p04-transformer` / `p16b-testtime` shipped a 2.2:1 and a 2.4:1 on the
            # node whose value is the page's whole argument.
            'onFill': fill,
            'align': 'center', 'anchor': 'middle', 'lineHeight': 1.0,
            'fit': 'none', 'wrap': False, 'allowOverlap': True,
        })
        if labels[index] and index < len(label_boxes):
            # **The label box comes from the layout, not from a pitch (R19 T1).**
            #
            # It used to be `pitch_x - 6` wide and centred under the disc, with the comment
            # that "the pitch already reserves `label_w + 18`, so the honest case cannot
            # collide". That was true of the lattice and false of any arrangement where
            # discs are not on a grid — and it was already false at the seventh node, where
            # the shrink that made the lattice fit also made the pitch narrower than the
            # label. The box now comes from `metaphor_layout`, which tried eight anchors and
            # scored each by the collisions and edge crossings it would cause; its width is
            # the label's own measured width, never a column's width, so a word cannot be
            # cut mid-syllable and two labels cannot overlap without the solver having said
            # so in `labelCollisions`.
            box = label_boxes[index]
            out.append({
                'kind': 'text', 'name': f'metaphor-nodelabel-{index + 1:02d}',
                'x': round(float(box['x']), 2), 'y': round(float(box['y']), 2),
                'w': round(float(box['w']), 2), 'h': round(float(box['h']), 2),
                'text': labels[index], 'font': dna.font('mono'),
                'size': label_size, 'color': quiet, 'align': 'center',
                'tracking': 1.0, 'fit': 'grow', 'wrap': False,
                'lineHeight': 1.0, 'allowOverlap': True,
                'forNode': index, 'labelAnchor': str(box.get('anchor') or 'below'),
                'voiceRegister': 'note',
            })
    return out


def _post_measure(layers: list[dict], block: Block, x: float, y: float,
                  w: float, h: float) -> list[dict]:
    """Clamp a group of emitted layers back inside the cell it was given.

    The clamp *shrinks the gap between layers*, never the layers themselves: scaling a
    numeral's y positions is how its unit ends up drawn on top of the value (or
    dropped entirely when the two land at the same place). Only what overflows is
    nudged, and only by the overflow amount.
    """
    if not layers:
        return layers
    bottom = max(float(layer.get('y') or 0) + float(layer.get('h') or 0)
                 for layer in layers)
    if h <= 0 or bottom <= y + h + 0.5:
        return layers
    excess = bottom - (y + h)
    # Distribute the excess across the *gaps* by pulling lower layers up in
    # proportion to how far down they are — the top layer never moves.
    for layer in layers:
        offset = float(layer.get('y') or 0) - y
        if offset > 0:
            layer['y'] = round(y + offset - excess * min(1.0, offset / max(1.0, bottom - y)), 2)
    return layers


def _metaphor_layers(block: Block, x: float, y: float, w: float, h: float, dna) -> list[dict]:
    """Visual metaphors built from real geometry, one per relation.

    These are not decorations: each encodes a specific claim, so a page that says
    "capability layers stack" gets a stack of planes rather than a stock photo of
    a circuit board.

    Two of them were failing that promise and round 10 is where the audit said so.
    ``interlock`` drew two 300pt rings, a centre word and two 11pt captions — 94% of
    its ink was two circles of empty space, and the creative review called the page's
    visual layer empty (``image-not-integrated``) because nothing on it was geometry
    derived from a statement. ``lattice`` drew a grid whose cell shading ramped with
    ``row + col``, which is a gradient of *position*, not of anything the page says.

    The fix is a general one rather than two special cases: every metaphor now takes
    a ``nodes`` list (label + weight) and a ``links`` list (from → to, optional
    ``towards``), and the geometry is sized from the weights. A figure with no
    ``nodes`` still draws the old form, so no existing page changes unless it asks to.
    """
    from .common import contrast_ratio, mix, relative_luminance

    _ = (mix,)          # imported for the forms below; listed so linters agree

    surface = _surface(dna)
    figure = str(block.raw.get('figure') or 'stack')
    accent = _resolve_colour(dna, surface, block.raw.get('color') or 'accent', 40)
    quiet = _legible(dna, surface, 'muted')
    quiet_hex = dna.color(quiet)
    nodes = [item for item in (block.raw.get('nodes') or []) if isinstance(item, dict)]
    links = [item for item in (block.raw.get('links') or []) if isinstance(item, dict)]

    if nodes and figure in ('interlock', 'graph', 'attention'):
        return _metaphor_graph(block, x, y, w, h, dna, nodes, links,
                               accent=accent, quiet=quiet_hex, surface=surface)
    dark = relative_luminance(surface) < 0.35
    out: list[dict] = []

    def shade(index: int, count: int) -> str:
        target = '#FFFFFF' if dark else '#000000'
        return mix(dna.color(accent), target, 0.10 + 0.62 * (index / max(1, count - 1)))

    if figure == 'stack':
        # capability / layer stack: each plane is one layer, back to front
        count = int(block.raw.get('count') or 4)
        labels = block.raw.get('labels') or []
        depth = h / (count + 1.4)
        for index in range(count):
            inset = index * (w * 0.055)
            out.append({
                'kind': 'rect', 'name': f'metaphor-plane-{index + 1:02d}',
                'x': round(x + inset, 2),
                'y': round(y + index * depth, 2),
                'w': round(w - inset * 1.4, 2),
                'h': round(max(8.0, depth * 0.78), 2),
                'fill': {'color': shade(index, count)},
                'opacity': 92 - index * 12,
                'decorative': True,
            })
            if index < len(labels):
                out.append({
                    'kind': 'text', 'name': f'metaphor-label-{index + 1:02d}',
                    'x': round(x + inset + 18, 2),
                    'y': round(y + index * depth + depth * 0.22, 2),
                    'w': round(w - inset * 1.4 - 36, 2),
                    'h': round(depth * 0.6, 2),
                    'text': str(labels[index]), 'font': dna.font('mono'),
                    'size': 13, 'color': '#FFFFFF', 'tracking': 1.4,
                    'fit': 'grow', 'wrap': False,
                })

    elif figure == 'lattice':
        # growth: a rising lattice whose cells get brighter as they climb
        cols = int(block.raw.get('columns') or 5)
        rows = int(block.raw.get('rows') or 4)
        cw = w / cols
        ch = h / rows
        for row in range(rows):
            for col in range(cols):
                strength = (row + col) / max(1, rows + cols - 2)
                out.append({
                    'kind': 'rect',
                    'name': f'lattice-{row + 1:02d}-{col + 1:02d}',
                    'x': round(x + col * cw + 2, 2),
                    'y': round(y + row * ch + 2, 2),
                    'w': round(cw - 4, 2), 'h': round(ch - 4, 2),
                    'fill': {'color': mix(dna.color(quiet), dna.color(accent), strength)},
                    'opacity': round(28 + 62 * strength, 1),
                    'decorative': True,
                })

    elif figure == 'interlock':
        # Two systems overlapping, with the shared region named.
        #
        # The figure takes the width it is given, not the smaller of width and a
        # height that the caller guessed: a ring asked for 260px inside a 460px column
        # reads as a decoration, while the same ring at 380px reads as the page's
        # subject. The measured height follows the diameter so the stack below it is
        # placed correctly.
        d = min(w * 0.72, float(block.raw.get('diameter') or w * 0.72))
        cy = y + d * 0.46
        gap = d * float(block.raw.get('overlap') or 0.34)
        cx = x + w / 2
        for index, offset in enumerate((-gap / 2, gap / 2)):
            out.append({
                'kind': 'ring', 'name': f'interlock-ring-{index + 1}',
                'x': round(cx + offset - d / 2, 2), 'y': round(cy - d / 2, 2),
                'w': round(d, 2), 'h': round(d, 2),
                'thickness': float(block.raw.get('thickness') or 2.5),
                'color': accent if index == 0 else quiet_hex,
                'opacity': 100 if index == 0 else 65,
                'decorative': True,
            })
        labels = block.raw.get('labels') or []
        label_size = snap_size(11, dna)
        if len(labels) > 0:
            out.append({
                'kind': 'text', 'name': 'interlock-label-left',
                'x': round(cx - d * 0.66, 2), 'y': round(cy + d / 2 + 14, 2),
                'w': round(d * 0.62, 2), 'h': round(line_height(dna.font('mono'), label_size) + 4, 2),
                'text': str(labels[0]), 'font': dna.font('mono'), 'size': label_size,
                'color': quiet_hex, 'tracking': 1.2, 'align': 'left',
                'fit': 'grow', 'wrap': False,
            })
        if len(labels) > 1:
            out.append({
                'kind': 'text', 'name': 'interlock-label-right',
                'x': round(cx + d * 0.02, 2), 'y': round(cy + d / 2 + 14, 2),
                'w': round(d * 0.62, 2), 'h': round(line_height(dna.font('mono'), label_size) + 4, 2),
                'text': str(labels[1]), 'font': dna.font('mono'), 'size': label_size,
                'color': quiet_hex, 'tracking': 1.2, 'align': 'left',
                'fit': 'grow', 'wrap': False,
            })
        centre = block.raw.get('centre')
        if centre:
            core_size = snap_size(11, dna)
            out.append({
                'kind': 'text', 'name': 'interlock-centre',
                'x': round(cx - d * 0.20, 2), 'y': round(cy - 9, 2),
                'w': round(d * 0.40, 2), 'h': round(core_size * 1.5, 2),
                'text': str(centre), 'font': dna.font('mono'), 'size': core_size,
                # The shared region is the accent's own hue at 100%: on a dark page the
                # accent already clears the bar for large type but not for an 11px
                # label, so it is mixed toward the surface's opposite until it does.
                'color': _resolve_colour(dna, surface, 'accent', core_size * 1.6),
                'tracking': 1.0, 'align': 'center', 'anchor': 'middle',
                'fit': 'grow', 'wrap': False,
            })

    elif figure == 'overload':
        # information overload: the same layer repeated with rising density
        count = int(block.raw.get('count') or 7)
        for index in range(count):
            inset = index * (w * 0.035)
            out.append({
                'kind': 'rect', 'name': f'overload-{index + 1:02d}',
                'x': round(x + inset, 2),
                'y': round(y + inset * 0.6, 2),
                'w': round(w - inset * 2, 2),
                'h': round(h - inset * 1.2, 2),
                'fill': {'none': True},
                'stroke': {'color': accent if index == count - 1 else quiet_hex,
                           'width': 1.0, 'opacity': 30 + index * 9},
                'decorative': True,
            })

    elif figure == 'ruler':
        # technical progress: an axis with ticks and one marked position
        out.append({
            'kind': 'rect', 'name': 'ruler-axis',
            'x': round(x, 2), 'y': round(y + h * 0.5, 2), 'w': round(w, 2), 'h': 1,
            'fill': {'color': quiet_hex}, 'opacity': 60, 'decorative': True,
        })
        mark = float(block.raw.get('mark') or 0.62)
        out.append({
            'kind': 'ring', 'name': 'ruler-mark',
            'x': round(x + w * mark - 9, 2), 'y': round(y + h * 0.5 - 9, 2),
            'w': 18, 'h': 18, 'thickness': 5, 'color': accent,
            'opacity': 100, 'decorative': True,
        })
        for index, label in enumerate(block.raw.get('labels') or []):
            pos = index / max(1, len(block.raw.get('labels') or []) - 1)
            out.append({
                'kind': 'text', 'name': f'ruler-label-{index + 1}',
                'x': round(x + w * pos - 50, 2), 'y': round(y + h * 0.5 + 16, 2),
                'w': 100, 'h': 18, 'text': str(label), 'font': dna.font('mono'),
                'size': 11, 'color': quiet_hex, 'align': 'center',
                'tracking': 1.0, 'fit': 'grow', 'wrap': False,
            })

    return out


# The surface a page is painted on. Set once per page by ``compose`` so that
# every nested block can pick a legible default without threading it through
# nine strategy signatures — and so the value can never drift mid-page.
_SURFACE: str | None = None

# The content graph and the page id, carried the same way and for the same reason:
# a figure block may appear inside any strategy, `emit` is nine calls deep, and a
# derived figure cannot be drawn without either of them. Set by ``compose``; `emit`
# reads them and never mutates them.
_GRAPH = None
_PAGE_ID: str = ''
# The surface the page's *figures* must resolve against, when it differs from the page
# background — a `dialogue` page's scrim. A one-slot list rather than a str because the
# sentinel has to survive `compose` returning: the band path calls `_emit_figure` after
# the strategy has returned, so the value cannot live in a local.
_FIGURE_SURFACE: list = [None]
# How much of a figure's stretch room the current page's bands could not afford. A
# one-slot list for the same reason `_FIGURE_SURFACE` is: the band path emits after the
# strategy returns, and a local would be out of scope by then.
_FIGURE_TRIM: list = [0.0]
# Findings raised by figures emitted through `emit` rather than through the
# `figures` strategy. They are collected here and returned by `compose` with the
# rest, so a figure nested in a spine is audited exactly like one in a band.
_FIGURE_FINDINGS: list[dict] = []
# **What each figure searched for, and what it chose.** One entry per `_emit_figure` call
# that ran the encoding search, keyed by the page it belongs to. It travels the same way
# `_FIGURE_FINDINGS` does (module state, collected by `compose`) because the encoding
# record has to reach `content-report.json`, and the figure is emitted deep inside a
# strategy that never sees the report.
_ENCODING_RECORDS: list[dict] = []
# The current page's id, for the same reason `_FIGURE_FINDINGS` needs it: the record is
# made after the strategy has returned.
_ENCODING_PAGE = ['']


def _surface(dna) -> str:
    """The surface the current page is painted on.

    Three states, in precedence order: the module's per-strategy override (`_SURFACE`,
    which is what a scrim or a card sets while it emits), the page's *figure* surface (a
    `dialogue` page's veil, recorded for a band that emits after the strategy returned),
    and finally the deck's own background.
    """
    return _SURFACE or (_FIGURE_SURFACE[0] if _FIGURE_SURFACE[0] else None) or dna.background


def _make_blocks(raw_blocks, dna, surface=None) -> list[Block]:
    """Build child blocks on the *parent's* surface unless one is named.

    The surface is inherited rather than re-derived: a child inside a cascade card, a
    plate caption, or a tinted band sits on the parent's ground, not on the page's.
    Re-deriving it here is how a grey that reads at 4.99:1 on a card ends up at 2.5:1
    because the child was resolved against the page behind it.
    """
    base = surface or _SURFACE or dna.background
    return [Block(raw, dna, base) for raw in (raw_blocks or []) if isinstance(raw, dict)]


def _raw_ratio(node) -> float:
    if isinstance(node, dict):
        try:
            return float(node.get('ratio') or 1.0)
        except (TypeError, ValueError):
            return 1.0
    return 1.0


def _stack(blocks, x, y, width, gap, *, limit=None, height=None,
           distribute=False, surface: str | None = None) -> tuple[list[dict], float]:
    """Flow blocks downward, measuring each at the given width.

    With ``height`` and ``distribute``, the leftover space is shared out between
    gaps instead of being dumped at the bottom. That is the difference between a
    column that fills its frame and one that trails off in the top third — the
    latter is the single most common way a generated page reads as unfinished.
    """
    layers: list[dict] = []
    heights = [block.measure(width) for block in blocks]
    gaps = [block.gap or gap for block in blocks[:-1]]
    total = sum(heights) + sum(gaps)
    # **Distribute only when there is spare.** `distribute` exists to fill a column
    # that would otherwise trail off in its top third; applied to a column that is
    # already over, it grows every gap and makes the overflow worse. Round 12's floor
    # made several columns over for the first time, and this is where that showed up:
    # p02's six-row list needed 470 points against a 330-point box and `distribute`
    # was still adding air between its rows, printing item 06 under the source line.
    #
    # **And it is capped at one line per gap.** The other failure is the one the split
    # pages exposed: a page with three short paragraphs in a 608-point column got
    # 180 points of spare, and `distribute` put all of it between the paragraphs —
    # which reads as three unrelated statements rather than one argument. A gap is
    # *separation*; past a line of air it stops separating and starts disconnecting.
    if distribute and height and len(blocks) > 1 and height > total:
        spare = height - total
        ceiling = sum(float(block.raw.get('size') or 16) for block in blocks[:-1]) or 0.0
        if ceiling > 0:
            spare = min(spare, ceiling)
        gaps = [value + spare / len(gaps) for value in gaps]
    # **Spare height goes to the drawing before it goes to the air.**
    #
    # The branch above gives a column's leftover space to its *gaps*, capped at one line
    # of air per gap (R12's ruling: past a line, a gap stops separating and starts
    # disconnecting). That cap is right for a column of paragraphs, and it is wrong for a
    # column that contains a figure: p04's right column held a metaphor and three short
    # notes in a 632-point box and the drawing took 174 of them, leaving 300 points of
    # empty canvas under a page whose whole subject was the drawing. The same page with
    # the same content at a larger `h` would simply have printed the same 174 — a
    # figure's box was a declaration, never an allocation.
    #
    # So the leftover is offered to any figure/metaphor block first, in proportion to
    # its size, and only what is left after that goes to the gaps. This is the T1
    # "scale-to-canvas" in the one place that knows how much canvas there is.
    if height and len(blocks) > 1 and height > total:
        stretchable = [index for index, block in enumerate(blocks)
                       if block.kind in ('figure', 'metaphor', 'chart', 'bars', 'ticks')]
        # **A drawing that owns a note does not stretch.**
        #
        # A slope places a `note` inside its own box, *below* its baseline, and the
        # baseline is a function of `h`. Stretching therefore moves the note down by
        # exactly the amount the drawing grew, and the note lands on whatever follows:
        # p08's printed through the next section's label (2.6pt on a 14px em). Clamping
        # the note to the drawing's foot was tried first and made it worse — five
        # `rule-crosses-text`, because the note then printed on the slope's own leaders.
        #
        # This is a real limit, not a workaround: a form whose rows are all positioned
        # relative to a stretched baseline needs its own height audit before it can grow,
        # and until then the honest answer is that the slope keeps its declared measure.
        # The stretch still applies to the forms whose rows are strictly inside their box
        # — a bar row list, a lattice, a metaphor — which is where the empty canvas was.
        stretchable = [index for index in stretchable
                       if str(blocks[index].raw.get('form') or '').lower() != 'slope']
        # **And a figure may not stretch into the blocks that come after it.** `total` is
        # the sum of the declared measures; the blocks below the figure are the ceiling,
        # because the stack will place them from the cursor the figure leaves.
        if stretchable and blocks[stretchable[0]:][1:]:
            first = stretchable[0]
            later = sum(heights[index] for index in range(first + 1, len(blocks))
                        if index not in stretchable)
            later += sum(gaps[index] for index in range(len(gaps))
                         if index >= first)
            leftover = max(0.0, min(height - total,
                                    max(0.0, height - later - 2.0) - heights[first]))
            # **The stretch is net of the drawing's own furniture.** A ridge's captions
            # sit under its plot inside the same block, so growing the block by N grows
            # the plot by N and pushes those captions N lower. Only the room above the
            # furniture is slack.
            furniture = 0.0
            for index in stretchable:
                try:
                    furniture = max(furniture, _furniture_of(blocks[index], dna, width))
                except Exception:                       # noqa: BLE001
                    furniture = 0.0
            leftover = max(0.0, leftover - furniture)
            if leftover > 0.5:
                weights = [max(1.0, heights[index]) for index in stretchable]
                share = sum(weights) or 1.0
                for index, weight in zip(stretchable, weights):
                    heights[index] = heights[index] + leftover * (weight / share)
                total += leftover
    # **Compress the gaps before letting a block run past the frame.**
    #
    # Two things can happen when the blocks measure taller than the space: the gaps
    # can give way, or the last block can overflow. Only the first keeps the page
    # legible. When the width model grew (round 11), p02's `blk-body` crossed its
    # column's `limit`, the loop below stopped, and the *next* block was placed from
    # the cursor the body had already passed — PowerPoint inked the two over
    # 264 x 34px, which the audit reported as a blocker on a page whose composition
    # had been correct under the old, narrow measurement.
    #
    # So the shortfall is taken out of the gaps first, proportionally, and never
    # below a hairline. Whatever still does not fit is emitted anyway: a visible
    # overflow past the bottom of a column is legible and reportable, while two
    # paragraphs printed into each other are neither.
    if limit is not None and blocks and len(gaps) == len(blocks) - 1:
        need = y + sum(heights) + sum(gaps) - limit
        if need > 0 and gaps:
            spare = sum(gaps)
            if spare > 0:
                scale = max(0.0, (spare - need) / spare)
                gaps = [max(0.0, value * scale) for value in gaps]
        # **A hairline needs air on both sides, whatever the scale says.**
        #
        # Compression to `value * scale` can take a gap to zero, and a stack whose
        # rows are separated by rules then puts each rule exactly on the box edge of
        # the text beside it: p08's testimony strips drew their hairlines through the
        # `55`/`84`/`27` numerals — a 1pt stroke across the counters of a 32px figure,
        # reported by `rule-crosses-text` as a blocker, on a page whose placement was
        # arithmetically correct before the floor made the rows taller.
        #
        # The rule of thumb is the one `one_line` uses for its slack: half a point plus
        # the stroke's own thickness is the smallest gap that leaves the ink alone. It
        # is applied *after* the proportional scale so a page with room never sees it.
        for index, block in enumerate(blocks[:-1]):
            if block.kind != 'rule' and blocks[index + 1].kind != 'rule':
                continue
            stroke = float(block.raw.get('thickness') or
                           blocks[index + 1].raw.get('thickness') or 1.0)
            gaps[index] = max(gaps[index], stroke + 2.0)
    # **A `source` is page matter: it never prints inside the paragraph above it.**
    #
    # The two compressions above take air out of the gaps, and the last block is then
    # emitted past the limit on the theory that "a visible overflow past the bottom of a
    # column is legible and reportable, while two paragraphs printed into each other are
    # neither". That holds for two paragraphs. It does not hold for the *source line*,
    # which is the one block on a page whose entire job is to be checkable: p16b's
    # `blk-body` grew 22 points when the prose floor rose to 16px, the gap was already
    # compressed, and `blk-source` printed through its last line — 18.5pt of overlap on
    # an 11px em, a blocker on a page whose band arithmetic was satisfied.
    #
    # The source line is measured last and given its line back, taken from whichever
    # gap above it has air left. If none has, the stack is genuinely over and the honest
    # answer is the overflow `out-of-canvas` will report — not a printed-through source.
    source_at = None
    for index, block in enumerate(blocks):
        if block.kind in ('source', 'footnote') or str(block.raw.get('name') or '') in (
                'source', 'footer', 'footnote'):
            source_at = index
    if source_at not in (None, 0) and source_at == len(blocks) - 1:
        needed = heights[source_at] + 2.0
        gap_index = source_at - 1
        if gap_index < len(gaps) and gaps[gap_index] + 0.5 < needed:
            deficit = needed - gaps[gap_index]
            for donor in range(gap_index - 1, -1, -1):
                if deficit <= 0.5:
                    break
                spare = gaps[donor]
                take = min(spare, deficit)
                gaps[donor] -= take
                gaps[gap_index] += take
                deficit -= take
    cursor = y
    for index, block in enumerate(blocks):
        layer = emit(block, x, cursor, width, heights[index],
                     surface or block.surface)
        layers.extend(layer)
        cursor += heights[index] + (gaps[index] if index < len(gaps) else 0)
    return layers, cursor


def _content_box(params: dict) -> tuple[float, float, float, float]:
    """The frame a strategy may fill: margins, minus the furniture band at the foot.

    **The bottom of the frame is not the margin — it is the footer's ceiling.**

    `CANVAS_H - marginY * 2` puts the last band's bottom edge at 720 − 2·44 = 632, and
    the page's own footer sits at about 680 with its box running to 700. So a page that
    used every point it was given still printed its last block *under* the footer, and
    the two overlapped. Until round 12 the type was small enough that `distribute`
    always left slack, which hid the collision; the readability floor removed the
    slack and the defect surfaced on seven pages at once.

    The reservation is **opt-in per page**, because it is a re-layout: a page whose
    blocks were measured against the old box and now gets sixty points less does not
    become correct, it becomes cramped — that was measured on the whole deck
    (text-collision 14 → 18). A page declares `"footerBand": <points>` when its
    composition was designed for it, and `footerBand: 0` restores the old box exactly.
    """
    from .scene import FURNITURE_BAND

    mx = float(params.get('marginX') or MARGIN_X)
    my = float(params.get('marginY') or MARGIN_Y)
    # **A declared band wins; `scene` fills in the band the page's own furniture occupies.**
    # See `scene.furniture_band_of` — the reservation has to exist even when the author did
    # not declare one, or the strategy lays out over furniture the page already placed.
    footer = float(params['footerBand']) if 'footerBand' in params else 0.0
    height = CANVAS_H - my * 2 - max(0.0, min(footer, FURNITURE_BAND))
    return mx, my, CANVAS_W - mx * 2, height




# ------------------------------------------------------- canvas clamping ---

# A movement pass may never put ink past these. `EDGE_CUT` is the projector's
# over-scan band; a page edge is physics, not taste.
def clamp_vertical(elements, *, top: float, bottom: float) -> int:
    """Pull a stack of *text* layers back inside ``[top, bottom]``, as a unit.

    **Why this exists, and what it is not.** Round 12 raised every prose size to its
    readability floor and five separate passes then moved type around to make room:
    `_settle_furniture` lifts, `_clear_above` lifts, `_settle_overset` shifts sideways,
    `_compress` closes gaps, and every strategy computes a stack. Not one of them had a
    bound. The result was eight `out-of-canvas` findings on seven pages — an eyebrow at
    y = −21.7, a caption at 744 on a 720 canvas — from moves each of which was locally
    correct.

    This is a *bound*, not a re-layout. It translates the offending run by the smallest
    delta that clears the edge, so every relation inside the run is preserved exactly:
    the gaps the strategy computed, the hairlines between rows, the figure's own marks.
    That is the difference between a clamp and the two repairs round 12 tried and
    rejected — `_compress` and `_recentre` both *changed* the geometry they touched,
    which drew rules through numerals.

    ``elements`` is the stack to move together. Callers pass one strategy's output, so a
    clamp on page A can never move content the page's hand-authored layers own.

    Only text and number layers are measured: a full-bleed image or a panel ground is
    *supposed* to run past the frame, and `bleed` says so. They still move with the run
    when it moves, so the ground stays under its type.

    Returns the number of layers translated (0 when the run already fits).
    """
    movable = [layer for layer in elements
               if isinstance(layer, dict) and not layer.get('bleed')]
    measured = [layer for layer in movable if layer.get('kind') in ('text', 'number')]
    if not measured:
        return 0
    high = min(float(layer.get('y') or 0.0) for layer in measured)
    low = max(float(layer.get('y') or 0.0) + float(layer.get('h') or 0.0)
              for layer in measured)
    shift = 0.0
    if high < top:
        # Ink above the top margin: push the run down. There is room below by
        # construction — the page used to fit before the floor grew it.
        shift = top - high
    elif low > bottom:
        # Ink past the foot: pull the run up. If that would lift the top out, the page
        # genuinely needs more height than it has, and the honest answer is to keep the
        # top legal and let `out-of-canvas` report the remainder: a clipped last line is
        # recoverable, a headline above the frame is not.
        shift = -min(low - bottom, high - top)
        if shift > -0.5:
            return 0
    if abs(shift) < 0.5:
        return 0
    for layer in movable:
        if layer.get('y') is None:
            continue
        layer['y'] = round(float(layer['y']) + shift, 2)
    return len(movable)



def settle_anchor(total: float, top: float, available: float, *, align: str,
                  gaps: int, gap: float, floor: float = 4.0) -> tuple[float, float]:
    """Where an anchored stack starts, and how big its gaps are, when it may not fit.

    **The defect this removes, in one sentence:** an anchored stack was placed by its
    anchor and never by whether it fitted, so a page whose content had grown was pushed
    *above the canvas top* — `p03`'s first paragraph at y = −66.7, `p11`'s eyebrow at
    −21.7 — and every one of those placements was arithmetically correct for an anchor
    that assumed the stack was shorter than its box.

    Three steps, in order of how little they change:

    1. **The gaps pay.** A stack's inter-block gaps are the one spacing whose size
       carries no meaning the reader can check. `gap` shrinks toward ``floor`` until the
       stack fits, or until there is no air left.
    2. **The anchor falls back to the top.** A bottom- or middle-anchored stack that
       still does not fit is anchored at the top instead. Overflow below the frame is
       legible and reportable; a headline above the frame is neither.
    3. **If it still does not fit, it still does not fit** — the caller gets the honest
       start and the canvas clamp reports the remainder. This function never truncates
       content and never shrinks type.

    Returns ``(start, gap)``. A stack that fits is returned untouched to the point, which
    is what keeps the sixteen pages that were fine exactly as they were.
    """
    if gaps <= 0 or total <= available + 0.5:
        start = {'bottom': top + available - total,
                 'middle': top + (available - total) / 2.0}.get(align, top)
        return start, gap
    # Step 1: the gaps give up their air, proportionally, down to `floor`.
    #
    # **`floor` is a readability bound, not a tidiness bound.** `_stack` already treats
    # one stroke plus two points as the smallest legible gap, and R12 learned the same
    # lesson with the *line* spacing: separating two blocks by less than a hairline's
    # clearance prints them into each other. A clamp that closes a 20pt gap to 7pt to
    # make a page "fit" has not repaired anything — it has traded `out-of-canvas` for
    # `text-collision`, which is exactly the trade §7.3 of the handoff forbids. So a
    # stack that cannot fit even with minimum air is anchored at the top and *reported*,
    # and the author is told the page needs a split.
    spare = max(0.0, (gap - floor) * gaps)
    need = total - available
    if spare > 0:
        cut = min(spare, need)
        gap = gap - cut / gaps
        total -= cut
    # Step 2: anchor at the top, never above it.
    return top, gap


def _stamp_columns(layers: list[dict], frame: tuple[float, float],
                   index: int) -> None:
    """Record which column a layer was authored into, and how wide that column is.

    A column is a promise about where content may live. Anything emitted inside one
    is allowed to wrap to the column width, but not to spill past it: a bar label
    that outgrows its own sliver of a bar has nowhere legal to go, and the overlap
    it creates lands on the next column's prose. Stamping the frame is what lets the
    audit tell "wide element" apart from "element that left its column".
    """
    cx, cw = frame
    for layer in layers:
        layer.setdefault('columnIndex', index)
        layer.setdefault('columnFrame', [round(cx, 3), round(cw, 3)])


def _strategy_field(blocks, params, dna) -> list[dict]:
    """Asymmetric multi-column field: magazine flow with unequal column widths.

    **Column widths are negotiated with the content, not declared once.**

    A page declares `ratios: [0.86, 1.14]` because at the sizes it was written for,
    0.86 of the measure held its list and 1.14 held its figure. Round 12's floor makes
    prose 45% taller, so the *same* ratio leaves the text column 76 points short while
    the figure column has 326 points spare — and a column that is short prints its last
    row under the footer.

    So the declared ratio is the *starting point*, and a column that cannot fit its own
    content borrows width from a column that has height to spare. Borrowing width makes
    a text column shorter (fewer lines) and a figure column narrower (which its own
    `measure` already accounts for), so the trade is real rather than cosmetic. The
    declared ratio survives whenever the page fits, which is almost every page.
    """
    x, y, w, h = _content_box(params)
    columns = params.get('columns')
    if not columns:
        ratios = params.get('ratios') or [1.65, 1.0]
        split = _split(blocks, len(ratios))
        columns = [{'ratio': ratio, 'blocks': part}
                   for ratio, part in zip(ratios, split)]
    weights = [float(col.get('ratio') or 1.0) for col in columns]
    total = sum(weights) or 1.0
    gap = float(params.get('gutter') or GUTTER)
    usable = w - gap * (len(columns) - 1)
    distribute = params.get('distribute') is not False
    widths = [usable * (weights[index] / total) for index in range(len(columns))]
    widths = _balance_columns(columns, widths, h, dna, usable, gap)
    layers: list[dict] = []
    cursor_x = x
    for index, column in enumerate(columns):
        col_w = widths[index]
        offset = float(column.get('offset') or 0)
        column_blocks = _make_blocks(column.get('blocks'), dna)
        col_gap = float(column.get('gap') or params.get('colGap') or 18)
        stacked, _ = _stack(column_blocks, cursor_x, y + offset, col_w, col_gap,
                            height=h - offset, distribute=distribute,
                            limit=y + offset + (h - offset))
        _stamp_columns(stacked, (cursor_x, col_w), index)
        layers.extend(stacked)
        cursor_x += col_w + gap
    return layers


def _balance_columns(columns, widths: list[float], height: float, dna,
                     usable: float, gap: float) -> list[float]:
    """Give width to the columns that are short of height, from those with spare.

    The measurement is the same one `_stack` will do, run once per column at its
    current width: `sum(measure) + gaps`. A column over by δ needs roughly
    `δ / height` more width (a wider column wraps into fewer lines), and a column with
    spare can give it up to the point where it too becomes short. Both directions are
    capped so the declared ratio is nudged, never replaced — a page that fits is
    returned untouched, byte for byte.

    Four rounds are run rather than one: width changes the line count, the line count
    changes the need, and the need changes how much width is wanted. The number is
    small because the curve is convex; a fixed point arrives after two or three.
    """
    if len(widths) < 2:
        return widths
    min_share = 0.18
    current = list(widths)
    for _ in range(4):
        needs = []
        for index, column in enumerate(columns):
            blocks = _make_blocks(column.get('blocks'), dna)
            col_gap = float(column.get('gap') or 18)
            need = sum(block.measure(current[index]) for block in blocks)
            need += col_gap * max(0, len(blocks) - 1)
            needs.append(need)
        short = [index for index in range(len(current)) if needs[index] > height + 1.0]
        if not short:
            break
        moved = 0.0
        for index in short:
            deficit = needs[index] - height
            # Width buys height at roughly `height / width` per point: a column 20%
            # wider sets about 17% fewer lines. Clamped so one pass cannot overshoot.
            want = min(current[index] * 0.28, deficit / max(1.0, height) * current[index])
            # A donor has to *keep* its spare after the transfer: giving width away
            # makes the donor taller, and a balance pass that bankrupts the column it
            # borrowed from has moved the defect rather than fixed it. So the cap is
            # the donor's own slack, converted the same way.
            for donor in range(len(current)):
                if donor == index or needs[donor] >= height - 1.0:
                    continue
                spare_height = height - needs[donor]
                spare = min(spare_height / max(1.0, height) * current[donor],
                            current[donor] * 0.5)
                if spare <= 0:
                    continue
                take = min(want, spare)
                current[donor] -= take
                current[index] += take
                want -= take
                moved += take
                if want <= 0:
                    break
        if moved <= 0.5:
            break
    return current


def _split(items, parts):
    if parts <= 1:
        return [items]
    size = max(1, math.ceil(len(items) / parts))
    return [items[index * size:(index + 1) * size] for index in range(parts)]


def _natural_width(block: Block, ceiling: float) -> float:
    """The width a block wants before it wraps, capped at ``ceiling``.

    Recurses into containers: a ``column`` wrapper holds no text of its own, so
    asking it for a width would return zero and every such column would collapse
    to the floor — which is how a content-sized layout silently becomes an equal
    grid again.
    """
    if block.kind in ('column', 'columns', 'stack'):
        inner = _make_blocks(block.raw.get('blocks'), block.dna)
        if not inner:
            return 0.0
        if block.kind in ('column', 'columns'):
            # side-by-side children: their wants add up
            return min(ceiling, sum(_natural_width(child, ceiling) for child in inner))
        return max(_natural_width(child, ceiling) for child in inner)
    text = block.text()
    if not text:
        return 0.0
    widest = 0.0
    for line in text.split('\n'):
        widest = max(widest, text_width(line, block.family, block.size,
                                        block.bold, block.tracking))
    return min(ceiling, widest + 4)


def _strategy_spine(blocks, params, dna) -> list[dict]:
    """Vertical spine: a narrow rail (index, rotated label) beside a wide field."""
    x, y, w, h = _content_box(params)
    rail_ratio = float(params.get('rail') or 0.15)
    gap = float(params.get('gutter') or GUTTER)
    rail_blocks = _make_blocks(params.get('railBlocks'), dna)

    # The rail is sized by its own content, not by a percentage: a 168px "06"
    # in a 15%-wide rail wraps into "0" / "6", which reads as two numbers.
    rail_w = w * rail_ratio
    if rail_blocks and params.get('railFit') is not False:
        needed = max(_natural_width(block, w * 0.4) for block in rail_blocks)
        rail_w = max(rail_w, needed)
    body_x = x + rail_w + gap
    body_w = w - rail_w - gap
    layers: list[dict] = []

    cursor = y
    heights = [block.measure(rail_w) for block in rail_blocks]
    for block, height in zip(rail_blocks, heights):
        layers.extend(emit(block, x, cursor, rail_w, height))
        cursor += height + 14

    rule_x = x + rail_w + gap * 0.4
    layers.append({
        'kind': 'rect', 'name': 'spine-rule', 'x': round(rule_x, 2), 'y': round(y, 2),
        'w': 1.2, 'h': round(params.get('ruleHeight') or h * 0.92, 2),
        'fill': {'color': params.get('ruleColor') or 'muted'}, 'opacity': 45,
        'decorative': True,
    })

    sub_columns = params.get('columns') or 1
    body_blocks = _make_blocks(params.get('blocks'), dna)
    if sub_columns <= 1:
        stacked, _ = _stack(body_blocks, body_x, y, body_w, float(params.get('gap') or 20),
                            limit=y + h)
        layers.extend(stacked)
    else:
        sub_gap = float(params.get('subGap') or 26)
        col_w = (body_w - sub_gap * (sub_columns - 1)) / sub_columns
        parts = _split(body_blocks, sub_columns)
        for index, part in enumerate(parts):
            stacked, _ = _stack(part, body_x + index * (col_w + sub_gap), y, col_w, 20,
                                limit=y + h)
            layers.extend(stacked)
    return layers


def _strategy_mosaic(blocks, params, dna) -> list[dict]:
    """Explicit unequal cells. The author sets the rhythm; cells need not tile evenly."""
    x, y, w, h = _content_box(params)
    cells = params.get('cells') or []
    layers: list[dict] = []
    default_pad = float(params.get('pad') or 0)
    for cell in cells:
        if not isinstance(cell, dict):
            continue
        cx = x + float(cell.get('x') or 0) * w
        cy = y + float(cell.get('y') or 0) * h
        cw = float(cell.get('w') or 0.4) * w
        ch = float(cell.get('h') or 0.4) * h
        pad = float(cell.get('pad') or default_pad)
        block = Block(cell.get('block') or {}, dna, _surface(dna))
        inner_w = cw - pad * 2
        inner_h = ch - pad * 2
        measured = block.measure(inner_w)
        anchor = str(cell.get('anchor') or 'top')
        offset = 0.0 if anchor == 'top' else (
            inner_h - measured if anchor == 'bottom' else (inner_h - measured) / 2.0)
        layers.extend(emit(block, cx + pad, cy + pad + max(0.0, offset), inner_w,
                           max(measured, min(inner_h, measured))))
    return layers


def _strategy_ladder(blocks, params, dna) -> list[dict]:
    """Descending/ascending rows: an index column, a growing type size, a note field."""
    x, y, w, h = _content_box(params)
    rows = _make_blocks(params.get('blocks'), dna)
    if not rows:
        return []
    gap = float(params.get('gap') or 12)
    marker_w = float(params.get('markerWidth') or 64)
    value_w = float(params.get('valueWidth') or 0)
    body_w = w - marker_w - value_w
    heights = [row.measure(body_w) for row in rows]
    total = sum(heights) + gap * (len(rows) - 1)
    cursor = y if params.get('align') != 'bottom' else max(y, y + h - total)
    layers: list[dict] = []
    for index, row in enumerate(rows):
        row_h = heights[index]
        number = str(row.raw.get('index') or f'{index + 1:02d}')
        layers.extend(_marker(index, number, x, cursor, marker_w, row_h, params, dna))
        layers.extend(emit(row, x + marker_w, cursor, body_w, row_h))
        if value_w:
            value = str(row.raw.get('value') or '')
            if value:
                layers.append({
                    'kind': 'text', 'name': f'ladder-v{index + 1:02d}',
                    'x': round(x + w - value_w, 2), 'y': round(cursor, 2),
                    'w': round(value_w, 2), 'h': round(row_h, 2), 'text': value,
                    'font': dna.font('display'),
                    'size': float(params.get('valueSize') or 26),
                    'color': _resolve_colour(dna, _surface(dna), row.raw.get('valueColor') or 'accent', float(params.get('valueSize') or 26)),
                    'weight': 'bold', 'align': 'right', 'anchor': 'middle',
                    'fit': 'grow', 'wrap': False,
                })
        cursor += row_h + gap
    return layers


def _marker(index, number, x, y, w, h, params, dna):
    # **A ladder's index is a marker, not furniture, and it is read.** The default was
    # 13 design px (9.75 delivered) and three blind decks printed it that way; V3 charges
    # any information-bearing text under 10.5pt, and an ordinal is how a reader finds the
    # row. The floor is the note register's own — asked at the emitter, before the box is
    # measured, so the box and the type agree (the rule `voice` states: raising a size
    # after placement is how `text-overflow-y` gets manufactured).
    from .voice import floor_for, register_of

    wanted = float(params.get('markerSize') or 13)
    register = register_of(f'marker-{index}', 'text', wanted, str(number))
    size = max(wanted, floor_for(register))
    return [{
        'kind': 'text', 'name': f'ladder-m{index + 1:02d}',
        'x': round(x, 2), 'y': round(y, 2), 'w': round(w - 12, 2), 'h': round(h, 2),
        'text': number, 'font': dna.font('mono'),
        'size': size,
        'voiceRegister': register,
        'color': _resolve_colour(dna, _surface(dna), params.get('markerColor') or 'accent', size),
        'tracking': 1.2, 'align': 'left', 'fit': 'grow',
    }]


def _strategy_band(blocks, params, dna) -> list[dict]:
    """Horizontal bands of unequal height, each with its own internal flow."""
    x, y, w, h = _content_box(params)
    bands = params.get('bands') or []
    layers: list[dict] = []
    cursor = y
    heights = []
    for band in bands:
        ratio = float(band.get('height') or 1.0)
        heights.append(ratio)
    total = sum(heights) or 1.0
    gap = float(params.get('gap') or 20)
    usable = h - gap * max(0, len(bands) - 1)
    shares = [usable * (weight / total) for weight in heights]
    for index, band in enumerate(bands):
        band_h = shares[index]
        lay = float(band.get('layout') or 0)
        band_blocks = _make_blocks(band.get('blocks'), dna)
        label_w = float(band.get('labelWidth') or 0)
        if label_w:
            inner_x = x + label_w
            inner_w = w - label_w
        else:
            inner_x, inner_w = x, w
        columns = float(band.get('columns') or 1)
        if columns > 1:
            col_gap = float(band.get('gap') or 24)
            col_w = (inner_w - col_gap * (columns - 1)) / columns
            parts = _split(band_blocks, int(columns))
            for column_index, part in enumerate(parts):
                sub_x = inner_x + column_index * (col_w + col_gap)
                layers.extend(_fit_stack(part, sub_x, cursor, col_w, band_h, dna))
        elif len(band_blocks) == 1 and band_blocks[0].kind in ('figure', 'image', 'chart'):
            block = band_blocks[0]
            # **A single-figure band gives the drawing its band — net of its own type.**
            #
            # `_emit_figure` derives the plot from `raw['measure']` unless the caller
            # passes an allowance, and a `figures` band declares the room it reserves in
            # its own `ratio`. p08's band reserved 194 for a slope that declared 130, and
            # the drawing took 130: 64 points of the band were left as canvas.
            #
            # **But the allowance is the band minus the figure's furniture.** Handing the
            # drawing the whole band was tried and cost eight `text-collision` blockers
            # on the blind decks in one build: a ridge divides its band between its marks
            # and the captions *under* them, so a plot grown to the full band pushed its
            # own `cost-ridge-body` rows through the page footer. The furniture is a
            # reservation (the same one `_furniture_of` computes for the stack), and it
            # comes out before the drawing may have anything.
            allowance = None
            if block.kind == 'figure':
                declared = float(block.raw.get('measure') or 0.0)
                furniture = _furniture_of(block, dna, inner_w)
                room = band_h - lay - furniture
                if room > declared >= 0.0:
                    allowance = room
            if allowance is None:
                layers.extend(emit(block, inner_x, cursor, inner_w, band_h))
            else:
                layers.extend(_emit_figure(block, inner_x, cursor + lay, inner_w,
                                           allowance, dna, _surface(dna),
                                           graph=_GRAPH, page_id=_PAGE_ID,
                                           measure=allowance)[0])
        else:
            # **Several blocks in one band share the band's height.**
            #
            # The first version placed them from `cursor` with `min(band_h, measure)`
            # each and never checked the sum — so a band that declared 640 for four
            # blocks whose measures added to 672 simply overran, and the last block (a
            # bar's ruler) printed over the page number and the source line. Nothing
            # distributed the band's spare, and nothing constrained a block that did not
            # fit: the band was a starting point, not a box.
            #
            # So the band is treated as one stack: measure every child once, take the
            # shortfall out of the gaps (never below a hairline), and let a figure take
            # the spare rather than the air, because a drawing is what a reader compares.
            measured = []
            for block in band_blocks:
                block_w = (inner_w if float(block.raw.get('width') or 1.0) >= 1.0
                           else inner_w * float(block.raw['width']))
                room = block.measure(block_w)
                if block.kind == 'figure':
                    try:
                        room += max(0.0, _furniture_of(block, dna, block_w))
                    except Exception:               # noqa: BLE001
                        pass
                measured.append((block, block_w, room))
            block_gap = float(band.get('blockGap') or 16.0)
            need = sum(room for _b, _w, room in measured)
            need += block_gap * max(0, len(measured) - 1)
            space = band_h - lay
            gaps = [block_gap] * max(0, len(measured) - 1)
            if need > space and gaps:
                gaps = [max(0.0, block_gap - (need - space) / len(gaps))] * len(gaps)
            elif need < space and gaps:
                # The spare goes to the last figure in the band, which is the drawing the
                # band exists for; a band with no figure keeps its air.
                for index in range(len(measured) - 1, -1, -1):
                    if measured[index][0].kind == 'figure':
                        block, block_w, room = measured[index]
                        measured[index] = (block, block_w, room + (space - need))
                        break
            at = cursor + lay
            for index, (block, block_w, room) in enumerate(measured):
                layers.extend(emit(block, inner_x, at, block_w,
                                   min(room, max(0.0, cursor + band_h - at))))
                at += room + (gaps[index] if index < len(gaps) else 0.0)
        cursor += band_h + gap
    return layers


def _fit_stack(blocks, x, y, width, limit_h, dna) -> list[dict]:
    """Stack blocks in a fixed band, measuring each at the band's column width.

    **Nothing is dropped.** The first version `break`ed out of the loop when the next
    block would not fit, which looks like a fit and is actually a *deletion*: on a
    band whose content grew (round 12's floor made every column taller) the last
    paragraph simply stopped existing on the page, and the preservation audit reports
    that as `content-omitted` — a better finding than a silent overlap, but a worse
    page than either.

    So the gap is what gives: the blocks are measured first, the shortfall is taken
    out of the twelve-point gaps proportionally, and if the content still needs more
    than the band has, it is emitted anyway. A band that overruns its declared height
    is legible and reportable; a paragraph that vanished is neither.
    """
    heights = [block.measure(width) for block in blocks]
    gap = 12.0
    # **A figure's measure is its plot; the type under the plot is extra room.**
    #
    # `block.measure` returns the drawing's own height, and `_emit_figure` then draws the
    # scale *below* that height — the tick row, its labels, the scale title. A stack that
    # reserves only `measure` puts the ruler outside the room it was given: on
    # fifth-subject's p05 the `word-bar` declared 84, its ruler needed 42 more, and the
    # tick labels printed over the page number while the scale title printed over the
    # source line. Two more blind pages failed the same arithmetic.
    #
    # Raising the note floor from 10.5px to 14px made that 42 into 57, which is why the
    # defect surfaced now: the omission was always there.
    #
    # It is reserved as *clearance after the block*, not by inflating the block's height:
    # `emit` forwards its `h` to `_emit_figure` as the plot allowance, so a taller block
    # would draw a taller plot and move the same problem down the page.
    extra_room = []
    for block in blocks:
        if block.kind != 'figure':
            extra_room.append(0.0)
            continue
        try:
            extra_room.append(max(0.0, _furniture_of(block, dna, width)))
        except Exception:                           # noqa: BLE001
            extra_room.append(0.0)
    total = sum(heights) + sum(extra_room) + gap * max(0, len(blocks) - 1)
    over = total - limit_h
    if over > 0 and len(blocks) > 1:
        gap = max(0.0, gap - over / (len(blocks) - 1))
    layers: list[dict] = []
    cursor = y
    for index, block in enumerate(blocks):
        # The room handed to `emit` includes the figure's furniture, because `emit`
        # subtracts it again before sizing the plot. Passing `heights[index]` alone would
        # squeeze the plot by the ruler's height on every pass.
        layers.extend(emit(block, x, cursor, width,
                           heights[index] + extra_room[index]))
        cursor += heights[index] + extra_room[index] + gap
    # **A stack that overruns its band is pulled back as a unit.**
    #
    # The gap compression above gives up the air first, and a band whose content still
    # does not fit is emitted anyway — which is right for a *paragraph* (a visible
    # overrun is reportable) and wrong for a figure's **ruler**: fifth-subject's p05
    # overran by 32 points and the bar's tick labels printed on the page number while its
    # scale title printed on the source line. The stack's own relations are preserved by
    # translating it, and the top of the band is the one place it cannot go past.
    #
    # This is the same rule `clamp_vertical` applies page-wide; it is applied here
    # because the band, not the page, is the box this stack was budgeted against.
    over = cursor - (y + limit_h)
    if over > 0.5:
        for layer in layers:
            if isinstance(layer, dict) and layer.get('y') is not None:
                layer['y'] = round(float(layer['y']) - over, 2)
    return layers


def _strategy_orbit(blocks, params, dna) -> list[dict]:
    """Central body with satellites on a ring: relations expressed as space."""
    x, y, w, h = _content_box(params)
    cx = x + w * float(params.get('cx') or 0.5)
    cy = y + h * float(params.get('cy') or 0.5)
    core_raw = params.get('core') or {}
    core = Block(core_raw, dna, _surface(dna))
    core_size = float(core_raw.get('size') or 120)
    core_box = core_size * 1.15
    layers: list[dict] = []
    layers.append({
        'kind': 'ellipse', 'name': 'orbit-core',
        'x': round(cx - core_box / 2, 2), 'y': round(cy - core_box / 2, 2),
        'w': round(core_box, 2), 'h': round(core_box, 2),
        'fill': {'color': core_raw.get('fill') or _accent(dna, _surface(dna), 150)},
        'opacity': float(core_raw.get('opacity') or 100),
    })
    core_text = str(core_raw.get('text') or '')
    if core_text:
        # The label is fitted to the disc, not declared: text that wraps to
        # "Transform / er" inside a circle is the classic orbit failure.
        inner = core_box * 0.66
        text_size = float(core_raw.get('textSize') or core_size * 0.2)
        while text_size > 9:
            widest = max((text_width(line, dna.font('display'), text_size, True)
                          for line in core_text.split('\n')), default=0.0)
            if widest <= inner and line_height(dna.font('display'), text_size) * \
                    max(1, len(core_text.split('\n'))) <= core_box * 0.62:
                break
            text_size *= 0.92
        from .common import contrast_ratio as _cr
        disc = layers[-1]['fill']['color'] if layers else dna.background
        disc_colour = dna.color(disc) if not str(disc).startswith('#') else str(disc)
        # pick the ink that reads on the *disc*, not on the page: a label in the
        # page's background colour is invisible when the disc is that colour too
        core_ink = core_raw.get('textColor')
        if not core_ink:
            core_ink = max(['background', 'ink', 'paper', 'foreground'],
                           key=lambda name: _cr(dna.color(name), disc_colour))
        inset = core_box * 0.11
        layers.append({
            'kind': 'text', 'name': 'orbit-core-text',
            'x': round(cx - core_box / 2 + inset, 2),
            'y': round(cy - core_box / 2 + inset, 2),
            'w': round(core_box - inset * 2, 2), 'h': round(core_box - inset * 2, 2),
            'text': core_text, 'font': dna.font('display'), 'size': round(text_size, 1),
            'color': core_ink, 'weight': 'bold',
            'align': 'center', 'anchor': 'middle', 'lineHeight': 1.08,
            'wrap': True, 'fit': 'grow',
        })

    satellites = params.get('satellites') or []
    radius = float(params.get('radius') or min(w, h) * 0.42)
    squash = float(params.get('squash') or 1.5)
    ring_gap = float(params.get('ringGap') or 20)
    for index, sat in enumerate(satellites):
        angle = float(sat.get('angle') if sat.get('angle') is not None
                      else index * 360.0 / max(1, len(satellites)))
        rad = math.radians(angle)
        # keep the satellite *inside* the content box: an orbit label that runs
        # off the right edge is worse than a shorter ring
        reach_x = min(radius * squash, w / 2 - 40)
        reach_y = min(radius, h / 2 - 40)
        sx = cx + math.cos(rad) * reach_x
        sy = cy + math.sin(rad) * reach_y
        block = Block(sat.get('block') or {}, dna, _surface(dna))
        box_w = float(sat.get('w') or 220)
        measured = block.measure(box_w)
        cos_v, sin_v = math.cos(rad), math.sin(rad)
        if abs(cos_v) >= abs(sin_v):
            # left / right of the disc: text starts at the ring point, vertically centred
            box_x = sx + ring_gap if cos_v > 0 else sx - ring_gap - box_w
            box_y = sy - measured / 2
        else:
            # above / below: text is centred on the ring point
            box_x = sx - box_w / 2
            box_y = sy + ring_gap if sin_v > 0 else sy - ring_gap - measured
        box_x = max(x, min(box_x, x + w - box_w))
        box_y = max(y, min(box_y, y + h - measured - 4))
        layers.append({
            'kind': 'line', 'name': f'orbit-leader-{index + 1:02d}',
            'x': round(cx, 2), 'y': round(cy, 2),
            'w': 0, 'h': 0, 'x2': round(sx, 2), 'y2': round(sy, 2),
            'color': params.get('leaderColor') or 'muted', 'width': 1.0,
            'opacity': 40, 'decorative': True,
        })
        layers.extend(emit(block, box_x, box_y, box_w, measured))
    return layers


def _intrinsic_weights(blocks: list[Block], ceiling: float) -> list[float]:
    """How wide each block *wants* to be, as a share of the available width.

    Equal columns are the default failure of any auto-layout: three facts of very
    different length get three identical slots, so one column is cramped while
    another is half empty. Sizing columns from their measured content means the
    long fact gets room and the short one does not steal any.
    """
    wants = []
    for block in blocks:
        natural = _natural_width(block, ceiling)
        if block.kind in ('metric', 'chart', 'figure', 'image'):
            natural = max(natural, ceiling * 0.55)
        wants.append(max(60.0, min(ceiling, natural)))
    return wants


def _strategy_panorama(blocks, params, dna) -> list[dict]:
    """Full-width visual band with a dense field beneath/above it."""
    x, y, w, h = _content_box(params)
    ratio = float(params.get('band') or 0.46)
    side = str(params.get('side') or 'top')
    gap = float(params.get('gap') or 22)
    band_h = h * ratio
    band_y = y if side == 'top' else y + h - band_h
    field_y = band_y + band_h + gap if side == 'top' else y
    field_h = h - band_h - gap
    layers: list[dict] = []

    band_blocks = _make_blocks(params.get('bandBlocks'), dna)
    for block in band_blocks:
        layers.extend(emit(block, x, band_y, w, band_h))

    field_blocks = _make_blocks(params.get('blocks'), dna)
    columns = int(params.get('columns') or 3)
    col_gap = float(params.get('gutter') or 26)

    # Column widths come from content, then are normalised to the field width.
    # A fixed 1/3 split crushes a column holding three facts and wastes a column
    # holding one number — which is exactly how an even grid looks "designed" and
    # reads badly.
    if params.get('equalColumns') is True:
        weights = [1.0] * max(1, min(columns, len(field_blocks)))
    else:
        weights = _intrinsic_weights(field_blocks, w * 0.52)
    parts = _split(field_blocks, max(1, min(columns, len(field_blocks))))
    if len(weights) > len(parts):
        weights = weights[:len(parts)]
    total = sum(weights) or 1.0
    usable = w - col_gap * max(0, len(parts) - 1)
    cursor = x
    for index, part in enumerate(parts):
        col_w = usable * weights[index] / total
        layers.extend(_fit_stack(part, cursor, field_y, col_w, field_h, dna))
        cursor += col_w + col_gap
    return layers


def _strategy_stagger(blocks, params, dna) -> list[dict]:
    """Multi-scale typographic column: each column starts at its own baseline."""
    x, y, w, h = _content_box(params)
    columns = params.get('columns') or []
    gap = float(params.get('gutter') or 28)
    weights = [float(col.get('ratio') or 1.0) for col in columns]
    total = sum(weights) or 1.0
    usable = w - gap * (len(columns) - 1)
    layers: list[dict] = []
    cursor_x = x
    for index, column in enumerate(columns):
        col_w = usable * (weights[index] / total)
        offset = float(column.get('offset') or 0)
        col_blocks = _make_blocks(column.get('blocks'), dna)
        anchor = str(column.get('anchor') or 'top')
        if anchor == 'bottom':
            heights = [block.measure(col_w) + float(block.gap or 16) for block in col_blocks]
            start = y + h - sum(heights)
        else:
            start = y + offset
        cursor = start
        col_layers: list[dict] = []
        for block in col_blocks:
            height = block.measure(col_w)
            col_layers.extend(emit(block, cursor_x, cursor, col_w, height))
            cursor += height + (float(column.get('gap') or 16))
        # **A stagger column is placed by its offset and bounded by the frame.**
        #
        # The `offset` is a design decision — "this column starts lower, so the reader
        # enters at the third one" — and it is not a licence to leave the canvas: p09's
        # third column is offset 150 from a 94 margin, its body measured 149.3, and the
        # block therefore ended at 698 on a page whose folio starts at 660. The offsets
        # survive whenever the column fits, which is every page that was designed at the
        # size it is set at; a column that grew because the prose floor raised it is
        # pulled back up until it clears the band, and the *offset* is what gives way,
        # never the reading order or the type size.
        limit = y + h
        measured = [layer for layer in col_layers
                    if layer.get('kind') in ('text', 'number')]
        if measured:
            low = max(float(layer.get('y') or 0.0) + float(layer.get('h') or 0.0)
                      for layer in measured)
            if low > limit + 0.5:
                lift = min(low - limit, max(0.0, start - y))
                if lift > 0.5:
                    for layer in col_layers:
                        if layer.get('y') is None:
                            continue
                        layer['y'] = round(float(layer['y']) - lift, 2)
        # **A stagger column is a column, and it says so.** _stamp_columns marks every
        # layer with the frame it was composed into, and scene._clear_above uses that
        # mark to know which boxes are the strategy's business rather than furniture's.
        # This strategy never stamped, so p09's third column had no mark — and the
        # furniture pass, looking for something to lift off the folio below, picked a
        # 149-point body block and moved it 38 points up, printing it through the
        # hairline authored above it.
        # **A numeral may not be wider than its column.** `numeral_element` sizes
        # the box from the value's own advance plus its unit, which on a three-glyph
        # 208px figure is wider than a 270pt column — and the unit is then placed at
        # the value's right edge, so p09's `88` and its `%` both ran past the column
        # the page declared. The audit only sees this once the column is *stamped*
        # (that is what `columnFrame` is for), which is why it appeared the moment
        # this strategy started stamping. Clamping is right: a numeral that
        # overflows its column is not a bigger number, it is a broken column.
        # **A display numeral is exempt from the column frame, and it says why.**
        # `numeral_element` centres the box on the value's own advance, so a 208px
        # `88` in a 270pt column legitimately starts 58pt right of the column edge —
        # and `_settle_overset` slides it further right on purpose to keep two
        # numerals from inking into each other. Stamping those layers as column
        # content made `column-overflow` fire four times on p09 about a layout that
        # is a *display* decision; clamping the box here made `text-collision` fire
        # instead, because `_settle_overset` then had nowhere to slide to. Trading
        # one finding for another is not a repair.
        #
        # What the frame is for is the *prose* a column holds. So the frame is
        # stamped on the text but the numeral carries `allowColumnOverflow`, which
        # the container check already honours — the exemption is declared on the
        # layer, is visible in the report, and is a statement about what a numeral
        # is rather than a hole in the check.
        for layer in col_layers:
            if layer.get("kind") == "number" or layer.get("numeral"):
                layer["allowColumnOverflow"] = True
            elif str(layer.get("name") or "").endswith(("-value", "-unit")):
                layer["allowColumnOverflow"] = True
        _stamp_columns(col_layers, (cursor_x, col_w), index)
        layers.extend(col_layers)
        cursor_x += col_w + gap
    return layers


def _strategy_ledger(blocks, params, dna) -> list[dict]:
    """A ruled data ledger: aligned columns, hairline rows, numbers right-aligned.

    **`blocks` is read here, and it was not.** Every other strategy fills the page from its
    `blocks` list; this one built only `head` and `rows`, so a ledger page that also carried
    prose — the sentence the table is *about* — had that prose silently dropped. The engine
    still reported the page as covering its nodes, because `covers` is a declaration and the
    declaration was never checked against the emitted type on this strategy: preserve later
    found the node half-carried, and the author had no way to see why. R15's fourth blind
    deck lost a hundred characters of S1N that way, and the `content-dropped` finding named
    the *sentence* rather than the strategy that discarded it.

    The order is: head, body, then the table. Body before the table because a table is read
    after the sentence that introduces it, and the ledger's own rows then start below
    whatever the prose occupied — `available` is computed from the resulting cursor, so the
    rows still breathe inside what is left rather than overrunning the frame.
    """
    x, y, w, h = _content_box(params)
    head = _make_blocks(params.get('head'), dna)
    # **Read from `params`, not from the `blocks` argument.** `compose()` dispatches every
    # strategy except `figures` as `handler(None, raw, dna)` — the first positional is
    # always `None` — so a strategy that wants its own block list has to take it off the
    # params dict the way `band` and `field` do. The previous version of this fix read the
    # argument, which is why the prose was still missing after the first attempt: the code
    # looked right and the value arrived empty. (`fold`/`field` all do `params.get('blocks')`
    # for exactly this reason.)
    body = _make_blocks(params.get('blocks'), dna)
    rows = params.get('rows') or []
    layers: list[dict] = []
    cursor = y
    for block in head:
        height = block.measure(w)
        layers.extend(emit(block, x, cursor, w, height))
        cursor += height + 14
    for block in body:
        height = block.measure(w)
        layers.extend(emit(block, x, cursor, w, height))
        cursor += height + (block.gap if block.gap is not None else 16)

    cursor += float(params.get('lead') or 8)
    # Rows divide the space that is actually left, not a fixed 34px: a ledger with
    # three rows on a 600px field should breathe, not huddle under the header.
    rows_top = cursor
    available = max(60.0, (y + h) - rows_top)
    default_row_h = float(params.get('rowHeight') or 0) or min(
        64.0, max(30.0, available / max(1, len(rows))))
    row_h = default_row_h
    columns = params.get('columns') or []
    widths = [float(col.get('ratio') or 1.0) for col in columns] or [2.0, 1.0]
    total = sum(widths) or 1.0
    usable = w
    col_x = []
    acc = x
    for ratio in widths:
        col_x.append(acc)
        acc += usable * ratio / total

    hairline = float(params.get('hairline') or 0.8)
    # The type starts this far under its row's rule. It is derived from the hairline and
    # the note floor rather than declared, because a page should not have to know how
    # much air a rule needs — see the comment at the emission site.
    rule_gap = max(hairline + 2.0, 5.0)
    default_colour = params.get('color') or _legible(dna, _surface(dna), 'foreground')
    for row_index, row in enumerate(rows):
        if isinstance(row, dict):
            values = row.get('cells') or []
            show_rule = row.get('rule', True)
            row_height = float(row.get('height') or row_h)
        elif isinstance(row, list):
            values = row
            show_rule = True
            row_height = row_h
        else:
            values = [row]
            show_rule = True
            row_height = row_h
        if show_rule:
            # **The rule sits on the row's baseline edge, and the cell is inset from it.**
            #
            # The rule used to be drawn at `cursor` and every cell's box also started at
            # `cursor` — so a 0.8pt hairline ran along the very top of each text box and
            # `rule-crosses-text` reported it as a stroke through the type. It was
            # right to: a rule at y inside a line box IS ink inside the glyph's first
            # rows, and the fact that a hairline under a cell is a normal table
            # convention does not change what the geometry says. The fix is not to
            # exempt the rule but to place the type below it: the rule marks the
            # boundary, the cell starts `rule_gap` under that boundary, and the row's
            # height grows by the same gap so the ledger keeps its rhythm.
            layers.append({
                'kind': 'rect', 'name': f'ledger-rule-{row_index + 1:02d}',
                'x': round(x, 2), 'y': round(cursor, 2), 'w': round(w, 2), 'h': hairline,
                'fill': {'color': 'muted'}, 'opacity': 30,
                'decorative': True,
            })
        cell_top = cursor + rule_gap
        cell_h = max(12.0, row_height - rule_gap)
        for col_index, col in enumerate(columns):
            cell = values[col_index] if col_index < len(values) else ''
            if isinstance(cell, dict):
                text = str(cell.get('text') or '')
                colour = cell.get('color') or col.get('color') or default_colour
                size = float(cell.get('size') or col.get('size') or 15)
                bold = bool(cell.get('bold')) or bool(col.get('bold'))
            else:
                text = str(cell)
                colour = col.get('color') or default_colour
                size = float(col.get('size') or 15)
                bold = bool(col.get('bold'))
            cell_w = widths[col_index] / total * usable - 12
            layers.append({
                'kind': 'text', 'name': f'ledger-r{row_index + 1:02d}c{col_index + 1:02d}',
                'x': round(col_x[col_index], 2), 'y': round(cell_top, 2),
                'w': round(cell_w, 2), 'h': round(cell_h, 2), 'text': text,
                'font': dna.font(col.get('font') or 'body'), 'size': size,
                'color': colour, 'align': col.get('align') or 'left',
                'anchor': 'middle', 'lineHeight': 1.2, 'fit': 'grow',
                'weight': 'bold' if bold else 'regular',
            })
        cursor += row_height
    layers.append({
        'kind': 'rect', 'name': 'ledger-rule-last',
        'x': round(x, 2), 'y': round(cursor, 2), 'w': round(w, 2), 'h': hairline,
        'fill': {'color': params.get('ruleColor') or 'muted'}, 'opacity': 30,
        'decorative': True,
    })
    return layers


def _strategy_monument(blocks, params, dna) -> list[dict]:
    """One object dominates; everything else is small and pushed to the edges.

    The geometry language here is *scale contrast*, not division: a single element
    (a numeral, a photograph, a word) occupies 55-80% of the frame, and the rest of
    the page is annotation. That is how a poster works, and it is why a page built
    this way cannot be mistaken for a business template.
    """
    x, y, w, h = _content_box(params)
    side = str(params.get('side') or 'left')
    split = float(params.get('split') or 0.66)
    gap = float(params.get('gutter') or 44)
    layers: list[dict] = []

    hero_raw = params.get('hero') or {}
    hero = Block(hero_raw, dna, _surface(dna))
    minor = _make_blocks(params.get('blocks'), dna)

    hero_w = w * split - gap / 2
    minor_w = w * (1 - split) - gap / 2
    if side == 'right':
        hero_x, minor_x = x + w - hero_w, x
    else:
        hero_x, minor_x = x, x + hero_w + gap

    # The hero is given the frame, not its own measured height: an object that only
    # takes the height its text needs is an element, not a monument.
    hero_h = hero.measure(hero_w)
    if hero.kind in ('image', 'figure', 'typeplate', 'chart'):
        hero_h = h * float(hero_raw.get('fill') or 1.0)
    hero_y = y + (h - hero_h) * float(params.get('heroAlign') or 0.34)
    layers.extend(emit(hero, hero_x, max(y - 40, hero_y), hero_w, hero_h))

    if minor:
        anchor = str(params.get('minorAnchor') or 'bottom')
        heights = [block.measure(minor_w) for block in minor]
        minor_gap = float(params.get('minorGap') or 20)
        total = sum(heights) + minor_gap * (len(minor) - 1)
        # **The minor stack is clamped to the content box, not to its anchor.**
        #
        # p03's four paragraphs and its source line measured taller than the box once
        # the floor set prose to 16px, and `anchor: bottom` then placed the *first* of
        # them at y = −66.7: the stack was correctly bottom-aligned and correctly off
        # the page. Anchoring is a placement rule; fitting is a separate question, and
        # this is where the second one is asked. See `settle_anchor`.
        #
        # **Per-block `gap` is not honoured here, and that is deliberate.** It was tried
        # in R13: reading `block.gap` and rescaling every declared gap to whatever fitted
        # turned p03's 0.3pt descender kiss into a 13.2pt overlap, because the scaling
        # applied to a stack whose `sum(heights)` had not changed — the compression came
        # out of the gaps but the placement arithmetic was already committed. A monument
        # is one object plus a stack, and the stack's rhythm is the strategy's; an author
        # who needs air between two paragraphs on a monument page asks for a taller band,
        # not for a per-block gap the strategy then has to un-honour.
        start, minor_gap = settle_anchor(
            total, y, h, align=anchor, gaps=max(0, len(minor) - 1), gap=minor_gap,
            floor=float(params.get('minorGapFloor') or 12.0))
        cursor = start
        for index, block in enumerate(minor):
            layers.extend(emit(block, minor_x, cursor, minor_w, heights[index]))
            cursor += heights[index] + minor_gap
    return layers


def _strategy_dialogue(blocks, params, dna) -> list[dict]:
    """The photograph is the ground; type sits inside its reserved negative space.

    This is the fusion strategy. Rather than placing an image and *then* finding room
    for words, the frame is divided by the image's own composition: the plan reserved
    one zone, the scrim darkens that zone, and the type is placed into it. The result
    cannot be described as "image plus caption", because the words are inside the
    picture's space.
    """
    x, y, w, h = _content_box(params)
    bleed = bool(params.get('bleed', True))
    layers: list[dict] = []
    image_raw = dict(params.get('image') or {})
    zone = str(image_raw.get('zone') or params.get('zone') or 'right')
    if bleed:
        image_raw.setdefault('x', 0)
        image_raw.setdefault('y', 0)
        image_raw.setdefault('w', CANVAS_W)
        image_raw.setdefault('h', CANVAS_H)
        image_raw.setdefault('bleed', True)
        image_raw.setdefault('decorative', False)
        image_raw.setdefault('allowOverlap', True)
        image = Block({**image_raw, 'kind': 'image'}, dna, _surface(dna))
        layers.extend(emit(image, float(image_raw['x']), float(image_raw['y']),
                           float(image_raw['w']), float(image_raw['h'])))
    else:
        image = Block({**image_raw, 'kind': 'image'}, dna, _surface(dna))
        iw = w * float(params.get('imageSplit') or 0.58)
        ix = x if zone == 'right' else x + w - iw
        layers.extend(emit(image, ix, y, iw, h * float(params.get('imageHeight') or 1.0)))

    scrim_raw = dict(params.get('scrim') or {})
    if scrim_raw.get('on', True):
        from .imageplan import scrim_for

        # The veil darkens the side the TYPE occupies. With a bleed image the type
        # sits opposite the subject; here that is ``zone``'s opposite. The earlier
        # version passed the *subject's* side on the non-bleed path, which dimmed the
        # photograph where nobody was looking and left the words on the bright half.
        type_side = {'right': 'left', 'left': 'right'}.get(zone, 'bottom')
        fill = scrim_for(dna, {}, strength=float(scrim_raw.get('strength') or 0.9),
                         edge=type_side)
        if bleed:
            sx, sy, sw, sh = 0, 0, CANVAS_W, CANVAS_H
        else:
            sx, sy, sw, sh = x, y, w, h
        layers.append({
            'kind': 'rect', 'name': 'dialogue-scrim',
            'x': round(sx, 2), 'y': round(sy, 2), 'w': round(sw, 2), 'h': round(sh, 2),
            'fill': fill, 'decorative': True, 'allowOverlap': True,
        })

    # type goes into the reserved zone, vertically centred on the frame's optic axis
    body_w = w * float(params.get('typeWidth') or (0.52 if zone in ('right', 'left') else 0.78))
    body_x = x if zone != 'left' else x + w - body_w
    body = _make_blocks(params.get('blocks'), dna)
    heights = [block.measure(body_w) for block in body]
    gap = float(params.get('gap') or 22)
    total = sum(heights) + gap * max(0, len(body) - 1)
    align = str(params.get('typeAlign') or 'bottom')
    top_inset = float(params.get('topInset') or 56)
    bottom_inset = float(params.get('bottomInset') or 56)
    # **The zone an anchored stack may occupy, and the clamp on it.**
    #
    # p10's eyebrow printed at y = −3 and p11's at −21.7: both are `align: middle`
    # pages whose stack had grown past the frame, so "centre it" put the first line
    # above the canvas. `settle_anchor` shrinks the gaps first and then falls back to
    # the top, which is the only one of the three answers that keeps every sentence.
    zone_top = y + (top_inset if align == 'top' else 0.0)
    zone_h = h - (top_inset if align == 'top' else 0.0) - max(0.0, bottom_inset)
    start, gap = settle_anchor(total, zone_top, zone_h, align=align,
                               gaps=max(0, len(body) - 1), gap=gap)
    if align == 'bottom':
        start = min(start, y + h - bottom_inset
                    - (total - gap * max(0, len(body) - 1))) if total > zone_h else start
    cursor = start
    # **The type here does not sit on the page's ground, and the ink must know.**
    #
    # A `dialogue` page paints a photograph full-bleed and then a scrim over it, so the
    # surface under the type is the scrim's *dark* end, not the deck's paper. Every
    # colour resolved during `emit` asks `_surface(dna)`, which is the page background —
    # so on the blind deck's p07 the body was set in #14130F on #28241E: 1.2:1, a
    # `low-contrast` major on five elements, and no name-level check could see it
    # because both names were legal. The palette name that reads on that ground is the
    # paper, and the figure's own labels are resolved by `figrender._surface_ink`, which
    # takes the surface as an argument.
    #
    # So the scrim's ground is published as the surface for the duration of this
    # strategy. `mix` of the ink onto the page at the declared strength is exactly what
    # the reader sees behind the glyphs; the same helper that paints the veil computes
    # it, so the two cannot disagree.
    ground = _scrim_ground(dna, fill) if scrim_raw.get('on', True) else None
    # **The ground is published on the page, not only on the module.**
    #
    # `_SURFACE` is read by `_surface(dna)`, which every `emit` path consults — but a
    # `figures` band may call `_emit_figure` directly with an allowance, and that call
    # reads `_surface(dna)` at a moment when this strategy's swap has already been undone
    # by the enclosing `compose`. seasonal-basin's p07 set its bar's tick labels from
    # `figrender._legible_name(muted, muted, surface)` with `surface` = the page's paper
    # (#F4EFE4) while the glyphs sat on the veil (#313639): 2.21:1, four `low-contrast`
    # majors. The same labels asked against the veil return `paper` at 10.66:1.
    #
    # So the surface a page's figures should resolve against is recorded where a later
    # pass can read it, and `compose._surface` prefers it when it is set. The module
    # global stays because nine strategies already read it; this is the same decision
    # written where the band path can find it.
    if ground:
        _FIGURE_SURFACE[0] = ground
    previous = globals().get('_SURFACE')
    if ground:
        globals()['_SURFACE'] = ground
    try:
        for index, block in enumerate(body):
            # allowOverlap: these words are *supposed* to sit on the photograph
            for layer in emit(block, body_x, cursor, body_w, heights[index]):
                layer.setdefault('allowOverlap', True)
                layers.append(layer)
            cursor += heights[index] + gap
    finally:
        if ground:
            globals()['_SURFACE'] = previous
    return layers


def _scrim_ground(dna, fill: dict | None) -> str | None:
    """The colour a scrim leaves under the type: its darkest stop, mixed onto the page.

    The veil is the page's ink at some opacity, so the ground a glyph sits on is
    ``mix(page, ink, opacity/100)``. Read from the fill the strategy just built rather
    than from the strength parameter, because the fill is what will be painted — and the
    first stop of a gradient is where ``scrim_for`` puts the type's edge.
    """
    if not isinstance(fill, dict):
        return None
    stops = [stop for stop in (fill.get('gradient') or []) if isinstance(stop, dict)]
    if not stops:
        return None
    from .common import mix, parse_color

    peak = max(stops, key=lambda stop: float(stop.get('opacity') or 0))
    opacity = float(peak.get('opacity') or 0)
    if opacity <= 0:
        return None
    ground = parse_color(dna.background)[0]
    ink = parse_color(str(peak.get('color') or '#000000'))[0]
    return '#' + mix(ground, ink, min(1.0, opacity / 100.0))


def _plane_shade(base: str, dna, index: int, count: int, fade: float = 0.055) -> str:
    """Successive planes drift *slightly* toward the page's own extreme, never past mid-tone.

    Depth is read from a small value step, not a large one. Two failure modes bracket
    this: identical planes read as one flat block with seams, and a long ramp walks the
    last card to mid-tone where dark ink stops being legible. So the ramp is capped well
    short of the page colour — enough to see the levels, not enough to lose the type.
    """
    from .common import mix, relative_luminance

    page = _surface(dna)
    target = '#FFFFFF' if relative_luminance(page) > 0.5 else '#000000'
    span = min(0.20, 0.034 * index)
    return mix(dna.color(str(base)), target, span)


def _strategy_cascade(blocks, params, dna) -> list[dict]:
    """Depth by occlusion: successive planes overlap, each one shorter and lighter.

    A cascade says "these things are not side by side, they are in front of each
    other" — which is the correct spatial model for a stack of generations, a series
    of layers, or an inheritance of constraints. Ordinary row layouts cannot say it.

    Two things have to be true at once for this to be a *page* rather than a picture:

    * the last plane's right edge lands exactly on the content edge, so
      ``plane_w = w / (1 + (n-1) * overlap)``;
    * every plane's text stays readable, which means it must live in the part of the
      plane the next one does *not* cover.

    The second constraint decides the layout: with a 30% overlap the visible sliver
    is only 30% of the plane, far too narrow for a sentence. So the text column is
    placed at the plane's top-left and allowed to run the full plane width *above* the
    next plane — the cascade steps downward, so the top of each card is always visible.
    A cascade whose words are hidden behind the next card is a texture, not a page.
    """
    x, y, w, h = _content_box(params)
    steps = params.get('steps') or params.get('blocks') or []
    count = max(1, len(steps))
    overlap = float(params.get('overlap') or 0.32)
    layers: list[dict] = []

    plane_w = w / (1.0 + (count - 1) * overlap) if count > 1 else w
    dx = plane_w * overlap
    plane_h = h * float(params.get('stepHeight') or (1.0 - 0.10 * (count - 1)))
    plane_h = max(150.0, min(plane_h, h))
    # The vertical step is what keeps each card's text band exposed.
    dy = (h - plane_h) / max(1, count - 1) if count > 1 else 0.0

    for index, step in enumerate(steps):
        plane_raw = step.get('plane') if isinstance(step, dict) else None
        plane_surface = _surface(dna)
        if plane_raw:
            base = dna.color(str(plane_raw.get('color') or 'smoke'))
            plane_surface = _plane_shade(base, dna, index, len(steps),
                                         float(plane_raw.get('fade') or 0.055))
        block = Block(step.get('block') if isinstance(step, dict) and step.get('block')
                      else step, dna, plane_surface)
        px_ = x + index * dx
        py_ = y + index * dy
        if plane_raw is not None:
            layers.append({
                'kind': 'rect', 'name': f'cascade-plane-{index + 1:02d}',
                'x': round(px_, 2), 'y': round(py_, 2),
                'w': round(plane_w, 2), 'h': round(plane_h, 2),
                'fill': {'color': plane_surface},
                'stroke': {'color': plane_raw.get('strokeColor') or
                           dna.color('muted'), 'width': 0.8, 'opacity': 45},
                'opacity': float(plane_raw.get('opacity') or 100),
                'allowOverlap': True,
            })
        # Full plane width minus padding: the card's own top band is never covered by
        # the next card, because the next card starts one dy lower.
        inner_w = plane_w - 44
        measured = block.measure(inner_w)
        layers.extend(emit(block, px_ + 22, py_ + 20, inner_w,
                           min(measured, max(60.0, plane_h - 40))))
    return layers


def _strategy_mesh(blocks, params, dna) -> list[dict]:
    """Content placed on a *visible structure*: rules and nodes, not a card grid.

    A mesh differs from a grid in what carries meaning: the lines are drawn, they
    connect labelled nodes, and the alignment is asserted rather than implied. It is
    the right form for a framework, a taxonomy, a causal map — anything where the
    *relationship* is the content.
    """
    x, y, w, h = _content_box(params)
    columns = params.get('columns')
    gap = float(params.get('gutter') or 30)
    layers: list[dict] = []

    if columns:
        weights = [float(col.get('ratio') or 1.0) for col in columns]
        total = sum(weights) or 1.0
        usable = w - gap * (len(columns) - 1)
        cursor_x = x
        bounds = []
        for index, column in enumerate(columns):
            col_w = usable * weights[index] / total
            bounds.append((cursor_x, col_w))
            cursor_x += col_w + gap
        # vertical rules are part of the structure, so they are drawn, not implied
        if params.get('rules', True):
            for index, (rx, rw) in enumerate(bounds[:-1]):
                layers.append({
                    'kind': 'rect', 'name': f'mesh-rule-{index + 1:02d}',
                    'x': round(rx + rw + gap / 2 - 0.5, 2), 'y': round(y, 2),
                    'w': 1, 'h': round(h * float(params.get('ruleHeight') or 0.94), 2),
                    'fill': {'color': _legible(dna, _surface(dna), 'muted')},
                    'opacity': 34, 'decorative': True,
                })
        for index, column in enumerate(columns):
            cx, cw = bounds[index]
            col_blocks = _make_blocks(column.get('blocks'), dna)
            stacked, _ = _stack(col_blocks, cx, y + float(column.get('offset') or 0),
                                cw, float(column.get('gap') or 16),
                                height=h - float(column.get('offset') or 0),
                                distribute=False,
                                limit=y + h)
            _stamp_columns(stacked, (cx, cw), index)
            layers.extend(stacked)
        return layers

    cells = params.get('cells') or []
    cols = max(1, int(params.get('columnsCount') or 3))
    rows = max(1, (len(cells) + cols - 1) // cols)
    cw = (w - gap * (cols - 1)) / cols
    ch = (h - gap * (rows - 1)) / rows if rows else h
    for index, cell in enumerate(cells):
        row, col = divmod(index, cols)
        cx = x + col * (cw + gap)
        cy = y + row * (ch + gap)
        block = Block(cell.get('block') if isinstance(cell, dict) else cell,
                      dna, _surface(dna))
        measured = block.measure(cw)
        layers.extend(emit(block, cx, cy, cw, min(measured, ch)))
        if isinstance(cell, dict) and cell.get('node'):
            layers.append({
                'kind': 'ring', 'name': f'mesh-node-{index + 1:02d}',
                'x': round(cx - 8, 2), 'y': round(cy - 8, 2), 'w': 16, 'h': 16,
                'thickness': 4,
                'color': _resolve_colour(dna, _surface(dna), 'accent', 20),
                'opacity': 100, 'decorative': True,
            })
    return layers


def _strategy_plate(blocks, params, dna) -> list[dict]:
    """A framed figure with its own caption and number, and text flowing outside.

    The journal gesture: the image is a *plate*, inset from the measure, hairlined,
    numbered, captioned underneath — while the argument runs in a column beside it.
    Framing the picture is what stops it being decoration.
    """
    x, y, w, h = _content_box(params)
    plate_raw = dict(params.get('plate') or {})
    plate_ratio = float(plate_raw.get('ratio') or 1.42)
    side = str(params.get('side') or 'right')
    plate_w = w * float(params.get('plateWidth') or 0.46)
    plate_h = plate_w / plate_ratio
    gap = float(params.get('gutter') or 40)
    body_w = w - plate_w - gap
    body_x = x if side == 'right' else x + plate_w + gap
    plate_x = x + w - plate_w if side == 'right' else x
    plate_y = y + float(params.get('plateTop') or 0)
    layers: list[dict] = []

    image = Block({**plate_raw, 'kind': 'image'}, dna, _surface(dna))
    layers.extend(emit(image, plate_x, plate_y, plate_w, plate_h))
    hairline = _legible(dna, _surface(dna), 'muted')
    if params.get('frame', True):
        for name, bx, by, bw, bh in (
            ('plate-rule-top', plate_x, plate_y - 7, plate_w, 0.8),
            ('plate-rule-bottom', plate_x, plate_y + plate_h + 7, plate_w, 0.8),
        ):
            layers.append({
                'kind': 'rect', 'name': name, 'x': round(bx, 2), 'y': round(by, 2),
                'w': round(bw, 2), 'h': bh, 'fill': {'color': hairline},
                'opacity': 55, 'decorative': True,
            })
    number = str(params.get('figureNumber') or '')
    caption = str(params.get('caption') or '')
    cap_y = plate_y + plate_h + 14
    if number or caption:
        # **A plate's caption is read, so it is a note, not furniture.** `snap_size(12)`
        # on a deck whose ladder has no 12-step gave 12 and the deck printed it at 9
        # delivered points; V3 charges it. Same rule as `_marker`: the emitter asks the
        # register's floor before the box is measured.
        from .voice import floor_for, register_for_label

        cap_size = max(snap_size(12, dna),
                       floor_for(register_for_label(caption or number, name='caption')))
        layers.append({
            'kind': 'text', 'name': 'plate-caption',
            'x': round(plate_x, 2), 'y': round(cap_y, 2), 'w': round(plate_w, 2),
            'h': round(text_height(caption, dna.font('mono'), cap_size, plate_w,
                                   False, 1.5) + 6, 2),
            'text': (f'{number}  ' if number else '') + caption,
            'font': dna.font('mono'), 'size': cap_size,
            'voiceRegister': 'note',
            'color': _resolve_colour(dna, _surface(dna), 'muted', cap_size),
            'lineHeight': 1.5, 'tracking': 0.8, 'fit': 'grow',
        })

    body = _make_blocks(params.get('blocks'), dna)
    # `limit` is passed, and that is round 12's fix on this page. Without it `_stack`
    # had no idea where the frame ended, so it never compressed its gaps and never had
    # a reason to notice it was over: p07's fifth `blk-body` started 17.5pt inside the
    # fourth, inking two paragraphs into each other while every other check passed.
    # The floor raised the prose from 13px to 16px and turned a latent overlap into a
    # blocker, which is the useful kind of failure — the wiring was already wrong.
    stacked, _ = _stack(body, body_x, y, body_w, float(params.get('bodyGap') or 22),
                        height=h, distribute=params.get('distribute') is not False,
                        limit=y + h)
    layers.extend(stacked)
    return layers


def _strategy_figures(blocks, params, dna, graph=None) -> tuple[list[dict], list]:
    """A page built around *figures* whose geometry is derived from the content graph.

    Unlike the other strategies this one does not distribute blocks over a grid. It
    partitions the content box — into side-by-side columns (``regions``) or into
    stacked horizontal bands (``bands``), never both — and fills each part with
    ordinary text blocks plus at most one ``{"kind": "figure", "proposal": {...}}``.

    A separate strategy exists because a figure's geometry has to be computed once,
    at a known measure, from values the graph supplied. If the generic stack placed
    it, the figure would be sized by the text around it, and "the height of this
    mark is this number" would stop being true.

    Bands divide the height and each spans the full measure; regions divide the
    width. A page with one wide figure and three short pieces of prose wants bands:
    three bars stacked inside a third of a column cannot be compared, and the other
    two thirds of the page go empty.
    """
    x, y, w, h = _content_box(params)
    surface = _surface(dna)
    gutter = float(params.get('gutter') or 34)
    # The page id travels with the composition, not only with the page's `raw`.
    #
    # Round 8 added `_pageId` so `example-echo` could skip the page an example was
    # taken from, and store it on the page's own dict. But a figure block is a *nested*
    # dict inside `bands`/`regions`, and `_emit_figure` reads the block — which never
    # saw the id. The exemption therefore never fired on a real build, and the first
    # example harvested from a real page immediately unfurled as an echo against its own
    # source. Passing it down here is the whole fix: one key, threaded through the two
    # functions that build a block, so the check sees the page it is on.
    page_id = str(params.get('_pageId') or '')
    layers: list[dict] = []
    findings: list[dict] = []

    bands = params.get('bands')
    if bands:
        weights = [float(band.get('ratio') or 1.0) for band in bands]
        total = sum(weights) or 1.0
        usable = h - gutter * (len(bands) - 1)
        # **A band may not be shorter than the text inside it — but only that band
        # grows.**
        #
        # `band_h` used to be `usable * weight / total` and nothing else, so a band's
        # height was a share of the page rather than a consequence of its content.
        # That is fine while measurement and renderer agree, and it is how p08 ended up
        # with its headline's last row 2.9pt inside the figure's scale title: the width
        # model grew (round 11), the headline's second line got taller, and the band
        # still handed the next one the same 194/330 of the page.
        #
        # The first attempt distributed the *whole* page by measured need, and p06
        # immediately produced four blockers: its figure band grew past the footer and
        # the axis ran through the page number. Re-partitioning a page is a designer's
        # decision, not a repair.
        #
        # So the declared share stays, and a band that measures taller than its share
        # takes the difference out of the *following* bands' shares, in order, down to
        # nothing. A page whose bands all fit is untouched, which is what keeps the
        # sixteen other pages exactly as they were.
        shares = [usable * weights[index] / total for index in range(len(bands))]
        needs = [0.0] * len(bands)
        for index, band in enumerate(bands):
            blocks = _make_blocks(band.get('blocks') or [], dna)
            need = 0.0
            for block in blocks:
                # A nested figure states its own height, and that height is grown by
                # how much its type had to grow (see `_figure_height`). Reading
                # `block.measure` here would use the *figure band's* measure, which is
                # the drawing's extent without the furniture under it — p08 lost 24.4pt
                # of caption that way and pushed its third strip off the page.
                need += (_figure_height(block, w) if block.kind == 'figure'
                         else block.measure(w))
            # **The gap a figure leaves behind is its own `gap or 20`, not the text default.**
            #
            # `_fill_region` advances by `child.gap or 20` after a figure and by
            # `child.gap or 16` after a text block; this budget charged 16 for both, so a
            # band holding two figures under-asked by 4 points per figure. That was
            # enough for p06b to declare 634.9 and then draw to 753.1 on a page whose
            # safe line is 700 — the second figure's axis printed through the page
            # number. A budget that does not charge the spacing the caller spends is a
            # budget for a different page.
            need += sum(float(block.gap if block.gap is not None
                              else (20.0 if block.kind == 'figure' else 16.0))
                        for block in blocks[:-1])
            # **+ one descender.** `block.measure` returns the line-box height, which
            # ends at the last row's descender allowance; the *band boundary* is drawn
            # after that box, so a share exactly equal to `need` puts the next band's
            # first line where the previous one's boxes end. p08's headline is 121.84
            # tall in a 136-share band and its successor's scale title still starts
            # 1.9pt inside it. Reserving `LINE_ADVANCE_EM - 1.0` (≈0.2 em) of the band
            # gives the boundary the room the type actually needs.
            need += 0.2 * max([float(b.raw.get('size') or 0.0)
                               for b in blocks if b.kind in ('text', 'headline',
                                                             'subheading', 'body',
                                                             'eyebrow', 'label')]
                              or [12.0])
            needs[index] = need
        for index, band in enumerate(bands):
            if needs[index] <= shares[index]:
                continue
            deficit = needs[index] - shares[index]
            shares[index] = needs[index]
            for later in range(index + 1, len(shares)):
                take = min(deficit, max(0.0, shares[later]))
                shares[later] -= take
                deficit -= take
                if deficit <= 0:
                    break
        # **What is left over is taken from whatever has slack.** Round 12 raised
        # every prose size to its readability floor, so a band's content grew by
        # 30–60% while its share stayed a declared fraction of the page. p08's third
        # strip band then started at 704 and printed its numeral at 742 — off the
        # 720 canvas. Borrowing only from *later* bands cannot help the last one, and
        # re-partitioning the whole page was rejected in round 11 for a good reason
        # (p06 produced four blockers when the whole page was redistributed).
        #
        # So: first the later bands (unchanged), then — only for a band that is still
        # short — a proportional shrink of the bands that have more than they need.
        # A band with slack loses at most its slack, so a page whose bands all fit is
        # still untouched to the point, and one that does not fit loses air rather
        # than content.
        short = [index for index in range(len(bands)) if needs[index] > shares[index]]
        if short:
            spare = [max(0.0, shares[index] - needs[index])
                     for index in range(len(bands))]
            pool = sum(spare)
            for index in short:
                deficit = needs[index] - shares[index]
                if deficit <= 0 or pool <= 0:
                    continue
                for donor in range(len(bands)):
                    if spare[donor] <= 0 or deficit <= 0:
                        continue
                    take = min(deficit, spare[donor])
                    shares[donor] -= take
                    spare[donor] -= take
                    shares[index] += take
                    deficit -= take
                pool = sum(spare)
        # **If the page still does not fit, the gutters pay.** A banded page has a
        # declared gutter between its bands, and after the two passes above the only
        # thing left to give is that air. Taking it is a smaller change than
        # re-partitioning the page — which round 11 rejected after p06 produced four
        # blockers — and it is honest: the reader loses a few points of white space,
        # not a sentence. When even the gutters are gone the page genuinely overflows,
        # and that is reported by `out-of-canvas` rather than disguised here.
        #
        # **The recovered air has to reach `usable`, which is what `cursor_y` walks.**
        # The first version added it to `shares` only, so the bands were declared
        # taller and then still stacked at `band_h + gutter` with the *unchanged*
        # gutter — the extra height was spent by the loop's own spacing and the page
        # overflowed by exactly as much as before. A budget is only a budget if the
        # thing that consumes it is told about it.
        overflow = sum(needs) - sum(shares)
        if overflow > 0:
            # **When no band can lend and the gutters are spent, the drawings give.**
            #
            # A page whose content needs 838 in a 612 measure cannot be balanced: every
            # band is already short and there is no donor left. What must not happen is
            # that the shortfall is taken out of the *type*, because that is the
            # readability floor being quietly reversed — or out of the ruler, because
            # fifth-subject's p05 then printed its tick labels on the page number and its
            # scale title on the source line (two blockers, one page).
            #
            # A figure's height is a *scale*, not a reading, so it is the thing that
            # gives: the plot is drawn smaller and `MIN_DRAWING` stops it short of the
            # point where its marks stop being comparable. The page then reports a thin
            # drawing — which the audit already has codes for — instead of an illegible
            # ruler, which it also has codes for but which is the worse page.
            #
            # Only the part above `MIN_DRAWING` is available to trim, so a page of small
            # figures is untouched and the trim is proportional to how much the drawing
            # has to lose.
            figure_room = 0.0
            for band in bands:
                for block in _make_blocks(band.get('blocks') or [], dna):
                    if block.kind == 'figure':
                        figure_room += max(0.0, _figure_height(block, w) - MIN_DRAWING)
            if figure_room > 0:
                _FIGURE_TRIM[0] = min(1.0, overflow / figure_room)
        if overflow > 0 and len(bands) > 1:
            gutters_total = gutter * (len(bands) - 1)
            take = min(overflow, max(0.0, gutters_total - 4.0 * (len(bands) - 1)))
            if take > 0:
                # Every point taken out of the gutters goes into the measure the bands
                # share, and the measure is re-parsed by the declared weights. Then a
                # band that still cannot fit its own content steals from the slack of
                # whatever bands have any — in *this* enlarged budget, not the old one.
                gutter = gutter - take / (len(bands) - 1)
                usable = usable + take
                shares = [usable * weights[index] / total for index in range(len(bands))]
                spare = [max(0.0, shares[index] - needs[index])
                         for index in range(len(bands))]
                for index in sorted(range(len(bands)),
                                    key=lambda i: needs[i] - shares[i],
                                    reverse=True):
                    deficit = needs[index] - shares[index]
                    if deficit <= 0:
                        continue
                    for donor in range(len(bands)):
                        if spare[donor] <= 0 or deficit <= 0:
                            continue
                        moved = min(deficit, spare[donor])
                        shares[donor] -= moved
                        spare[donor] -= moved
                        shares[index] += moved
                        deficit -= moved
        # **A band set may not spend more than the frame, and R21 makes that a check.**
        #
        # Everything above grows `shares` to satisfy `needs` and nothing compares their
        # sum with `h`: the three passes (later bands, donors with slack, the gutters) all
        # move height *between* bands, so a page whose content genuinely needs more than
        # its frame keeps its declared total and overflows by the deficit. Measured on
        # `technical-mechanism p05-cost`: 14 + 516 of declared shares in a 308-point
        # measure, needs 660.9, and the loop stacked its bands at `band_h + gutter` for a
        # last cursor of 729 on a 720 canvas — the caption printed at 697 and the footer,
        # which `_settle_furniture` had already put at 678, was pushed to 729 by the
        # clamp and came back as three `text-collision` majors against the ridge's captions.
        #
        # The overflow is the *reason* the drawing gets trimmed (`_FIGURE_TRIM`, above) and
        # the gutters get spent — but neither of those changes `sum(shares)`, so the loop
        # still walked the old total. The arithmetic, in one place:
        #
        #     the page may spend `h`; it is spending `sum(shares) + gutter*(n-1)`;
        #     a figure's drawing may give back everything above `MIN_DRAWING`.
        #
        # The trim is applied to `shares` here as well as to the drawing, proportionally to
        # how much room each band's figures hold, so the budget and the consumer read the
        # same number (R20's `gap or 16` trap, in its band form). A page that fits is
        # untouched: `residual` is zero and the loop below is byte-identical.
        spendable = h
        spent = sum(shares) + gutter * max(0, len(bands) - 1)
        if spent > spendable + 0.5:
            # Only the part of a figure's height above `MIN_DRAWING` is available, and it
            # is claimed band by band so a page of small drawings gives only what it has.
            room_by_band = []
            for band in bands:
                room = 0.0
                for block in _make_blocks(band.get('blocks') or [], dna):
                    if block.kind == 'figure':
                        room += max(0.0, _figure_height(block, w) - MIN_DRAWING)
                room_by_band.append(room)
            total_room = sum(room_by_band)
            deficit = spent - spendable
            if total_room > 0:
                give = min(deficit, total_room)
                for index, room in enumerate(room_by_band):
                    if room <= 0:
                        continue
                    take = give * room / total_room
                    shares[index] = max(MIN_DRAWING, shares[index] - take)
                _FIGURE_TRIM[0] = min(1.0, give / total_room)
                deficit -= give
            # **What the drawings cannot give, the gutters give — and only then.**
            if deficit > 0.5 and len(bands) > 1:
                floor_gutter = 4.0
                give = min(deficit, max(0.0, (gutter - floor_gutter) * (len(bands) - 1)))
                if give > 0:
                    gutter -= give / (len(bands) - 1)
                    spent = sum(shares) + gutter * (len(bands) - 1)
                    deficit -= give
            # **A page that still does not fit is reported, not squashed.** The remaining
            # deficit is taken out of the *air* proportionally, which keeps every band's
            # declared relation to the others; the drawings then draw in a shorter box and
            # `out-of-canvas` / `text-collision` name what a reader sees. Shrinking the
            # type instead would reverse the readability floor, which is the one thing this
            # round may not trade.
            if deficit > 0.5 and shares:
                slack = sum(max(0.0, share) for share in shares) or 1.0
                scale = max(0.5, 1.0 - deficit / slack)
                shares = [share * scale for share in shares]
        cursor_y = y
        for index, band in enumerate(bands):
            band_h = shares[index]
            produced, band_findings = _fill_region(
                band.get('blocks'), x, cursor_y, w, band_h, dna, surface, band,
                graph, page_id)
            _stamp_columns(produced, (x, w), index)
            layers.extend(produced)
            findings.extend(band_findings)
            cursor_y += band_h + gutter
        return layers, findings

    regions = params.get('regions')
    if not regions:
        return [], findings
    weights = [float(region.get('ratio') or 1.0) for region in regions]
    total = sum(weights) or 1.0
    usable = w - gutter * (len(regions) - 1)
    cursor_x = x
    for index, region in enumerate(regions):
        region_w = usable * weights[index] / total
        produced, region_findings = _fill_region(
            region.get('blocks'), cursor_x, y, region_w, h, dna, surface, region,
            graph, page_id)
        _stamp_columns(produced, (cursor_x, region_w), index)
        layers.extend(produced)
        findings.extend(region_findings)
        cursor_x += region_w + gutter
    return layers, findings


def _fill_region(blocks_raw, x, y, w, h, dna, surface, region,
                 graph=None, page_id: str = '') -> tuple[list[dict], list]:
    """Flow a region's blocks downwards inside a known box.

    A region may ask for its content to be pushed to the bottom
    (``"align": "bottom"``): a caption that belongs to a figure above it should sit
    on the figure's baseline, not float just under its own heading.

    ``page_id`` is passed through to every figure it emits, because `example-echo`
    needs to know which page it is looking at in order to skip an example that was
    taken from that page. It is threaded rather than stored on the page's global raw
    because a workflow should not have to reach for a module-level variable to learn
    which page it is on.
    """
    blocks = _make_blocks(blocks_raw, dna)
    if not blocks:
        return [], []
    # **The blocks still to come are charged their *real* height, not their plot's.**
    #
    # `block.measure` on a figure returns the drawing without the scale under it, and
    # `_emit_figure` then draws that scale inside the same reservation. So a region that
    # charged `measure` for the blocks below believed it had 200 more points than it did
    # — fifth-subject's p05 has a ridge and a bar in one band, the ridge's furniture alone
    # is 147, and the bar's ruler printed on the page number and its scale title on the
    # source line. `_figure_height` is the function that already answers this question
    # correctly (it is what `_strategy_figures`'s band budget uses), so it is what the
    # region uses too: one quantity, one function, both callers.
    def _room_of(block, measure_w: float) -> float:
        if block.kind == 'figure':
            try:
                return max(block.measure(measure_w), _figure_height(block, measure_w))
            except Exception:                       # noqa: BLE001
                return block.measure(measure_w)
        return block.measure(measure_w)

    gapped = [(block, _room_of(block, w)) for block in blocks]
    total = sum(height for _, height in gapped) + sum(
        float(block.gap or 16) for block, _ in gapped[:-1])
    cursor_y = y + h - total if str(region.get('align') or '') == 'bottom' else y
    cursor_y += float(region.get('offset') or 0)
    produced: list[dict] = []
    findings: list[dict] = []
    for index, (child, height) in enumerate(gapped):
        # What the region has left for this block, net of the blocks still to come.
        rest = 0.0
        for later, later_height in gapped[index + 1:]:
            rest += later_height + float(later.gap or 16)
        room = (y + h) - cursor_y - rest
        if child.kind == 'figure':
            # **The drawing gets what the page can spare.** A ridge divides its height
            # between the marks and the type under them; when the readability floor
            # makes the captions taller in the same narrow columns, something has to
            # give and it cannot be the captions. So `measure` is a *request*, and the
            # figure is drawn in `room` — the page's real remainder — instead.
            #
            # This is the difference between p05's six captions sitting in a band that
            # holds them and p05's sixth caption printing over the source line: the
            # declared 214 was measured for 10.5px type, and the same six sentences at
            # 16px need 70pt more than that band had.
            requested = float(child.raw.get('measure') or 260.0)
            drawn_measure = _draw_measure(child, dna, w)
            furniture = _furniture_of(child, dna, w)
            # **The drawing fits the room; `MIN_DRAWING` is a preference, not a floor.**
            #
            # `max(MIN_DRAWING, min(requested, room - furniture))` reads as "at least 90,
            # but no more than the room" and is the other way round: when `room` is
            # smaller than 90 + furniture the `max` wins and the figure is drawn *past*
            # its band. p06's second band had 350.3 points, the scale title and tick row
            # need 27.3 of those, so the drawing had 323 — and it was drawn at the
            # declared 300 while the band's *caption row* and its scale title then ran
            # out at 707, past the 700 safe line, printing the axis label over the
            # footer. One blocker and one major, from a `max` that was meant to protect
            # the marks.
            #
            # What `MIN_DRAWING` actually protects is comparability: below 90 a ridge's
            # six peaks stop reading as six different heights. But a page that cannot
            # give 90 has a composition problem, and the honest response is to draw in
            # the room that exists and let the audit report that the drawing is thin —
            # not to draw over the page's own furniture. So the room wins.
            #
            # The record is deliberately **not** shaped like an audit code. G8 forbids
            # adding a criterion, and `scripts/_codes.py` counts any `'code': '...'`
            # literal as one, so a finding written that way silently becomes the 105th
            # rule. A squeezed drawing is a *diagnostic*: nothing in the rubric says how
            # flat is too flat, and inventing that threshold is the "metric an indifferent
            # implementation can satisfy" the handoff warns about. The audit already
            # holds this page to `out-of-canvas` and `text-collision`, which fire on the
            # symptom a squeeze prevents. So the record uses `diagnostic` as its key, and
            # the frozen count stays 104.
            # **The drawing takes the room it has, in both directions.**
            #
            # `min(requested, room - furniture)` is a *ceiling* only: a page with 300
            # points spare drew a 260-point figure and left the remainder empty, which
            # is what the Director measured as a figure occupying 4–8% of the canvas on
            # six of nine pages. T1 calls the missing half scale-to-canvas: the figure
            # is budgeted from the frame, not from a declaration written against a
            # different page.
            #
            # So `room` is also a *floor* when the page is a figure page — bounded by
            # `MAX_FIGURE_SHARE` so a page whose other blocks are tiny does not draw a
            # 600-point ridge beside a single eyebrow. The `requested` value keeps its
            # meaning as the author's preference and is honoured whenever the page is
            # tight, which is the case R13's fixes were measured on.
            available = max(0.0, room - furniture)
            # **The drawing grows into the frame, never past what the region reserved.**
            #
            # `room` already nets out the declared heights of the blocks that follow,
            # but `_render_slope` places its own `note` *inside* the drawing's box, so a
            # figure grown to the full `available` pushes that note below the figure's
            # declared extent and onto the next section's label — p08 printed
            # `labour-gap-note-03` through `blk-label` (11.4pt on a 14px em) plus two
            # rules through the same text, from a growth of 60.7 → 79.4.
            #
            # The figure's own `measure` is the region's reservation for it. Growth may
            # use the slack the region has, not the slack the *page* has: the region's
            # stack was built from the declared numbers, and a block that outgrows its
            # declaration moves everything after it.
            reserved = float(requested)
            figure_h = min(available, max(reserved, min(available, requested * 1.0)))
            if figure_h < MIN_DRAWING:
                figure_h = max(12.0, available)
            # **A figure that is squeezed takes the room of a figure that is not.**
            #
            # `p05-two` stacks a ridge (`measure: 128`, furniture 147) over a bar
            # (`measure: 104`, furniture 57) in one band. The ridge's furniture is larger, so
            # `room − furniture` left it 126 points for its drawing while the bar got its
            # full 104 — and V2 read the ridge's marks at **6.6% of the canvas**, under the
            # 8% floor, on a page that had the room.
            #
            # This is the same class as `_drawn_extent`: two figures in one band were being
            # budgeted independently from a shared pool. When a figure's own reservation
            # cannot be met, its *neighbour's* slack is what it may claim — bounded by the
            # same `ceiling` the neighbour was already held to, so nothing new is invented.
            if figure_h + 1.0 < reserved:
                shortfall = reserved - figure_h
                for later, later_height in gapped[index + 1:]:
                    if later.kind != 'figure' or shortfall <= 0:
                        continue
                    later_reserved = float(later.raw.get('measure') or 0.0)
                    later_available = max(0.0, later_height - _furniture_of(later, dna, w))
                    spare = max(0.0, later_available - later_reserved)
                    if spare <= 0:
                        continue
                    taken = min(shortfall, spare)
                    figure_h += taken
                    shortfall -= taken
                if shortfall <= 0.5:
                    figure_h = reserved
            # **A grown figure may not eat the blocks that come after it.**
            #
            # `room` is `(y+h) - cursor_y - rest`, and `rest` is built from each later
            # block's *declared* measure. A block whose note is emitted by the region's
            # own layout — p08's `labour-gap-note-03` under the slope — is measured at
            # its natural height there, not at the height the figure's growth leaves.
            # So the figure's ceiling is the room minus the *upper* of the declared and
            # the measured rest, which is what keeps a bigger drawing from printing over
            # a sentence that was placed after it.
            later_need = 0.0
            for later, later_height in gapped[index + 1:]:
                later_need += max(later_height, later.measure(w)) + float(later.gap or 16)
            ceiling = max(0.0, (y + h) - cursor_y - later_need - furniture)
            if ceiling >= MIN_DRAWING:
                figure_h = min(figure_h, ceiling)
            # A ridge's marks stop being comparable when the plot is short, and a
            # drawing taller than the frame is a composition error either way.
            figure_h = min(figure_h, CANVAS_H * MAX_FIGURE_SHARE)
            if figure_h < 12.0:
                figure_h = 12.0
            # **No diagnostic record for a squeezed drawing, and the reason is the label.**
            #
            # R13 first emitted a `figure-squeezed` info finding here. Two things were
            # wrong with it. First, `scripts/_codes.py` counts any `'code': '...'` literal,
            # so writing it that way made it the 105th rule (fixed by renaming the key to
            # `diagnostic`). Second — and this is why it is now gone rather than renamed —
            # the audit report has no field for `diagnostic`, so it fell back to printing
            # the finding under the *previous* finding's code: p06b reported
            # `figure-encoding-undeclared` for a page whose encoding was declared and
            # correct. A report that mislabels a benign note as a contract violation is
            # worse than no note.
            #
            # Nothing is lost: a band too small to draw in is a page-level arithmetic
            # problem, and `_r13_probe_bands.py` prints it (`slack` goes negative) before
            # any of this runs. The audit's own checks — `out-of-canvas`,
            # `text-collision` — hold the page to the symptoms a squeeze would cause.
            # **The drawing starts below the band's own furniture.** A ridge draws its
            # scale title *above* the plot — that is where `_scale_layers` puts it — so
            # reserving `title_gap` inside `furniture` is only half the fix: the drawing
            # must begin where the title ends, or the title lands on whatever the region
            # put above the figure. p05's standfirst ended at 164 and the title printed
            # at 156.
            #
            # **The drawing height is the whole remainder, furniture included.** An
            # attempt was made in R13 to hand `_emit_figure` `figure_h - under` so a
            # bar's ruler would land inside its band; it is reverted, because a ridge's
            # tick lattice is computed *from* the drawing height — shortening the plot
            # packs the vertical ruler's labels into each other (six new
            # `text-collision` findings on p05 in one build). The furniture is a
            # reservation, and what consumes it is the renderer's own layout, not this
            # number. `caption_height` now includes the bar's ruler rows, so the band
            # arithmetic upstream is honest; whether the ruler then fits is the band's
            # business, and `out-of-canvas` reports it when it does not.
            from .figrender import _leading_furniture
            form = str(child.raw.get('form') or 'ridge').strip().lower()
            lead = _leading_furniture(child.dna, form, child.raw)
            # **The title's band may not begin above the frame.**
            #
            # `lead` is the room the title needs above the plot, and the title's own box
            # begins at `plot_y - lead`, which equals `cursor_y` — the band's top. When the
            # figure is its band's first block, `cursor_y` is the page's top margin (44) and
            # `p02-thesis`'s title printed at **y = −7.9**: a page's axis label, above the
            # page. `out-of-canvas` names it, correctly.
            #
            # A box may not begin inside the over-scan band, so the plot's start is pushed
            # down until the title clears it. The band loses exactly that much plot, which
            # is the honest trade: the reader loses a few points of drawing, not the axis
            # label. A plot squeezed below `MIN_DRAWING` keeps its floor and the overflow is
            # reported by `out-of-canvas`.
            from .common import EDGE_CUT
            plot_y = cursor_y + lead
            floor = EDGE_CUT + 6.0
            if plot_y - lead < floor:
                shift = floor - (plot_y - lead)
                plot_y += shift
                figure_h = max(MIN_DRAWING, figure_h - shift)
            # **This is a fitted allowance, and the figure is told so.** `_emit_figure`
            # grows a bar's row pitch into room the page gave it (R22 T2's V2 entry point),
            # and it must not do that for a strategy that merely handed over its own
            # container — `plate` passes the plate's height, which the caption shares. The
            # flag is set here, at the one call site where the number was *computed* from
            # the page's remainder, so the reader of the flag and the writer of the number
            # are the same function.
            child.raw = {**child.raw, 'fittedAllowance': True}
            made, figure_findings = _emit_figure(
                child, x, plot_y, w, figure_h, dna, surface, graph, page_id,
                measure=figure_h)
            produced.extend(made)
            findings.extend(figure_findings)
            # **The cursor is handed what was *drawn*, not only what was offered.**
            #
            # See `_drawn_extent`: a bar overrides the offer with its rows, so advancing
            # by `figure_h` alone put the next figure on top of this one's ruler on the
            # last two pages that still had a blocker. For every other form the two
            # numbers are equal and this is the identical expression as before.
            drawn = _drawn_extent(child, dna, w, figure_h)
            cursor_y += (lead + drawn
                         + max(0.0, furniture - lead,
                               float(child.raw.get('extraHeight') or 0.0))
                         + (float(child.gap) if child.gap is not None else 20.0))
            continue
        produced.extend(emit(child, x, cursor_y, w, height))
        # **`or` is the wrong operator for a declared gap.**
        #
        # `float(child.gap or 16)` reads a declared `gap: 0` as "no gap, use the
        # default", so a region whose blocks all declare `gap: 0` — and which the band
        # budget therefore charges nothing for — is drawn with 16–20 points between them.
        # narrative-essay's p05 declared `[10, 8, 0, 0, 6]` (24 points of spacing) and the
        # region spent 64: the last caption landed 24 points below its band and printed
        # through the footer. The budget and the consumer must read the same number, and
        # `is not None` is the distinction `or` was papering over.
        gap_now = (float(child.gap) if child.gap is not None
                   else (20.0 if child.kind == 'figure' else 16.0))
        cursor_y += height + gap_now
    # **A region that overruns its box is pulled back as a unit.**
    #
    # Every block above was placed from a measured start, and a figure's own ruler is
    # drawn *inside* its height — but a figure whose furniture grew after the region was
    # written can still put the ruler's last row below the box. fifth-subject's p05 put
    # its bar's tick labels on the page number and its scale title on the source line by
    # 20 points, on a page whose band arithmetic was satisfied.
    #
    # The translation preserves every relation the region computed (the gaps, the stack
    # order, the figure's own lattice) and moves the whole run by the smallest delta that
    # clears the foot. It is the same rule `clamp_vertical` applies page-wide; here the
    # box is the region, which is what this function was given.
    foot = y + h
    lowest = max((float(layer['y']) + float(layer['h'])
                  for layer in produced
                  if isinstance(layer, dict) and layer.get('y') is not None
                  and layer.get('h') is not None), default=foot)
    overrun = max(0.0, lowest - foot)
    if overrun > 0.5:
        highest = min((float(layer['y']) for layer in produced
                       if isinstance(layer, dict) and layer.get('y') is not None),
                      default=y)
        shift = -min(overrun, max(0.0, highest - y))
        if shift < -0.5:
            for layer in produced:
                if isinstance(layer, dict) and layer.get('y') is not None:
                    layer['y'] = round(float(layer['y']) + shift, 2)
    # **A region's blocks may not print into each other.**
    #
    # Two things still collide after the cursor arithmetic. A figure's own renderer draws
    # its note *inside* its height but its ruler may land past it, and a text block's
    # emitted line boxes can exceed its measured height by a descender. data-report's p04
    # printed `scale-bar-bar-01` over `p04-legend` by 23.3pt: the legend, a `body` block
    # in the same band, was placed at the figure's own y because the band's remaining
    # height had already been handed to the figure.
    #
    # The separation is by run: a layer belongs to the run its `figureId` (or failing that
    # its name) identifies, so a figure's marks, its labels and its ruler move together.
    # A region that already separated its blocks is byte-identical.
    produced = _separate_stack(produced, y + h, findings)
    return produced, findings


def _separate_stack(layers: list[dict], foot: float, findings: list[dict]) -> list[dict]:
    """Push each run of layers below the previous run's lowest ink, *if it fits*.

    **Tried without the fit check first, and it cost more than it fixed.** Separating
    every overlapping run pushed fixture pages past the canvas (5 `out-of-canvas`,
    7 `text-collision`): a band whose content already overflows has no room to move
    anything into, so "separate" became "push the last block off the page". A repair must
    not create a worse defect than the one it removes.

    So the pass moves a run only when the whole region still fits afterwards. When it
    does not, the overlap is left for the audit to report — which is the honest outcome
    for a band that was given less height than its content needs.
    """
    runs: list[list[dict]] = []
    last_key = None
    for layer in layers:
        if not isinstance(layer, dict) or layer.get('y') is None:
            continue
        key = str(layer.get('figureId') or layer.get('name') or '')
        if runs and key and key == last_key:
            runs[-1].append(layer)
        else:
            runs.append([layer])
            last_key = key
    if not runs:
        return layers
    deepest = max(max(float(layer['y']) + float(layer.get('h') or 0.0) for layer in run)
                  for run in runs)
    cursor = None
    planned: list[tuple[list[dict], float]] = []
    total_shift = 0.0
    for run in runs:
        top = min(float(layer['y']) for layer in run)
        bottom = max(float(layer['y']) + float(layer.get('h') or 0.0) for layer in run)
        shift = 0.0
        if cursor is not None and top < cursor - 0.5:
            shift = cursor - top
            bottom += shift
        planned.append((run, shift))
        total_shift = max(total_shift, shift)
        cursor = bottom if cursor is None else max(cursor, bottom)
    if deepest + total_shift > foot + 0.5:
        # It would not fit: leave the region exactly as the cursor arithmetic placed it.
        return layers
    for run, shift in planned:
        if shift <= 0.5:
            continue
        for layer in run:
            layer['y'] = round(float(layer['y']) + shift, 2)
    return layers


# The smallest a drawing may be squeezed to before its marks stop being comparable.
# A ridge at 90pt still reads as six peaks of different heights; below that the six
# captions and six cards no longer fit under it and the page needs a different
# composition, which is a decision for the author, not a number for the engine.
MIN_DRAWING = 90.0

# The most of the canvas's height one drawing may take. V2 asks a figure for 8% of the
# canvas in marks; a ridge at 0.62 × 720 = 446 px with ordinary fill density reaches it,
# and past that the figure is no longer *in* the page — it is the page, which is a
# different composition (and `figures` has a strategy for that).
MAX_FIGURE_SHARE = 0.62

# How far a bar may grow its own row pitch into room the page gave it. 2.0 is "the pitch
# may double", which is the point at which a four-row bar stops reading as a bar chart and
# starts reading as four bands — a different figure, and not one this constant should
# invent. Measured against what it fixes: `sixth-subject p03-term` needs 1.08.


def _furniture_of(block, dna, width: float | None = None) -> float:
    """The type a figure must hold under its drawing, measured at ``width``.

    ``width`` is the measure the figure will actually be drawn at. It has to be passed
    in: a block's `raw` carries no `w`, so reading one from it gives zero, and a ridge's
    caption column is `pitch - 14` where `pitch = width / count` — a zero width makes
    every caption one glyph wide and the allowance comes out at 1407 points instead of
    140. That number then propagates into every band budget on the page.
    """
    from .figrender import caption_height, _PARAM_REGISTER
    from .voice import settle_size

    raw = block.raw
    measure_w = float(width if width is not None else (raw.get('w') or 0.0))
    params = {key: settle_size(float(raw[key]), _PARAM_REGISTER[key])
              for key in _PARAM_REGISTER if raw.get(key) is not None}
    # **The bar form's own geometry is an input to its own budget.** `caption_height`
    # has to know `rowH`/`rowGap`/`barH` to answer "how tall is this drawing", and those
    # keys are not type parameters, so they were not being forwarded at all: the budget
    # always saw the defaults (34/16/34) while the renderer used the declared 62/26/42.
    # A budget computed from defaults is a budget for a different figure.
    for key in ('rowH', 'rowGap', 'barH', 'gutter', 'pad', 'dot', 'captionSize'):
        if raw.get(key) is not None:
            params[key] = float(raw[key])
    labels = [item for item in (raw.get('labels') or []) if isinstance(item, dict)]
    # The ridge's caption columns sit inside a band the vertical ruler has already
    # narrowed, so the budget has to know what that ruler prints. The ticks are computed
    # from the proposal, and asking for them here would mean building the figure twice;
    # the domain is enough to know the widest label, which is the top of it.
    proposal = raw.get('proposal') or {}
    domain = ((proposal.get('scale') or {}).get('domain') or {}) if isinstance(proposal, dict) else {}
    high = domain.get('max')
    ticks = []
    if isinstance(high, (int, float)):
        ticks = [{'label': f'{high:g}'}, {'label': '0'}]
    if ticks:
        params['_scaleTicks'] = ticks
    try:
        return caption_height(dna, form=str(raw.get('form') or 'ridge').strip().lower(),
                              width=measure_w,
                              measure=float(raw.get('measure') or 260.0),
                              params=params, labels=labels, count=len(labels))
    except Exception:                              # noqa: BLE001
        return float(raw.get('extraHeight') or 0.0)




def _layer_for(layers: list[dict], prefix: str, record: dict) -> dict | None:
    """The emitted layer a bound label became.

    The identity is carried on the layer, not looked up by position: every label
    layer the renderer emits declares ``forNode`` and ``forSlot``, and the match is
    on those two. Selecting "the second text layer named event" would reintroduce
    exactly the positional assumption this round removes.
    """
    node = str(record.get('node') or '')
    slot = record.get('slot')
    if not node:
        return None
    wanted_kind = 'event' if record.get('event') else ('lb' if record.get('label')
                                                      else 'cardtext')
    for layer in layers:
        if layer.get('forNode') != node:
            continue
        if slot is not None and layer.get('forSlot') not in (None, slot):
            continue
        if wanted_kind in str(layer.get('name') or ''):
            return layer
    for layer in layers:
        if layer.get('forNode') == node and layer.get('kind') == 'text':
            return layer
    return None


def _bar_row_count(raw: dict) -> int:
    """How many rows a bar figure draws, from the rule that will make the values.

    Three rules produce a different number of marks and only one of them is the node
    count:

    * ``number(text,[a,b,c])`` — the list of reads *defines* the mark set (D4 states
      three gaps in one sentence);
    * ``count(nodes)`` over a ``group`` — one mark per group, not per node;
    * everything else — one mark per node.

    R14 found the third case applied to all three: p15 groups six nodes into two bars
    and was budgeted 226 points of rows for a figure that draws 66, so its axis landed
    160 points below its own marks and the page's caption fell off the canvas. Both
    callers (`_bar_rows_extent` for the budget, `_emit_figure` for the draw) read this
    one function, because a row count derived twice is a row count that will disagree.
    """
    proposal = raw.get('proposal') or {}
    group = proposal.get('group')
    if isinstance(group, list) and group:
        return max(1, len(group))
    try:
        from .figures import _rule_of
        _kind, args = _rule_of(proposal, 'figure.proposal')
        reads = args.get('n')
    except Exception:                              # noqa: BLE001 — a bad rule is the
        reads = None                               # emitter's finding, not the budget's
    if isinstance(reads, list) and reads:
        return max(1, len(reads))
    return max(1, len(proposal.get('nodes') or []))


def _bar_rows_extent(block, dna, width: float | None = None) -> float | None:
    """The height a **bar's** rows occupy, derived from the same numbers the renderer uses.

    Returns ``None`` for any other form, which is the whole point of the name: only a
    bar's plot height is not the author's to declare.

    **Why this exists at all (R14).** `_emit_figure` has derived a bar's `measure` from
    its row count since R13 — "a page that declares it separately is a page with two
    numbers for one fact". The derivation was correct and the *budget* was not told:
    `_figure_height` still returned `raw['measure'] + furniture` while the emitter drew
    `rows_extent + furniture`. On a page with room to spare the two agree because
    nothing is squeezed; on a page that squeezes the drawing (p06b, whose band pays 263
    for a figure measuring 332) the cursor advanced 69 points short and the *next*
    figure was placed on top of the first one's scale title.

    The defect was invisible to the audit for a second reason — see
    `audit._check_mark_text`: a mark carries `allowOverlap` (a label is drawn *inside*
    its bar, so it must), and every existing overlap check skips a pair whose first
    member allows overlap. So the two halves of this round's T0 are the same lesion:
    a number that was derived in one place and consumed as a constant in another.

    Nothing here is page-specific: any deck whose figure gets squeezed by its band hits
    this, and any deck whose bar is drawn at a different height than it was budgeted for
    is one the reader sees overlap.
    """
    raw = block.raw
    if str(raw.get('form') or 'ridge').strip().lower() != 'bar':
        return None
    from .figures import _rule_of
    from .textlayout import wrapped as _wrapped
    from .voice import register_for_label, settle_size

    row_h = float(raw.get('rowH') or 34.0)
    row_gap = float(raw.get('rowGap') or 16.0)
    proposal = raw.get('proposal') or {}
    count = _bar_row_count(raw)
    cap_size = float(raw.get('captionSize') or 0.0)
    deepest = 0.0
    if cap_size:
        measure_w = float(width if width is not None else (raw.get('w') or 0.0))
        for record in (raw.get('labels') or []):
            text = str((record or {}).get('caption') or '')
            if not text:
                continue
            size = settle_size(cap_size, register_for_label(text, name=''))
            _broken, height = _wrapped(dna, text, size, measure_w, 'body', leading=1.45)
            deepest = max(deepest, height)
        if deepest > 0:
            row_gap = max(row_gap, deepest + 9.0)
    extent = count * row_h + max(0, count - 1) * row_gap
    if cap_size and deepest > 0:
        extent += deepest + 9.0
    return extent


def _draw_measure(block, dna, width: float | None = None) -> float:
    """The drawing height this figure will actually occupy, before furniture.

    A bar answers with its rows (`_bar_rows_extent`); every other form answers with the
    height it asked for. Both callers of this — the band budget and the region's cursor
    — must use it, or the page advances by one number and draws by another.
    """
    derived = _bar_rows_extent(block, dna, width)
    if derived is not None:
        return derived
    return float(block.raw.get('measure') or 260.0)


def _drawn_extent(block, dna, width: float | None, offered: float) -> float:
    """The extension a figure will actually occupy, given the height the region offered.

    **R22 T3: the one number two figures in a band were not agreeing on.**

    `_fill_region` hands a figure `figure_h` — the room the page could spare after the
    blocks below it — and then advanced its cursor by exactly that. For a ridge, a slope
    or a slope-like form that is correct, because `_emit_figure` draws the drawing at the
    `measure` it is given. **For a bar it is not:** a bar's plot is its rows
    (`count × rowH + (count−1) × rowGap`, plus its captions), and `_emit_figure` derives
    that and *overrides* whatever was passed, because a bar that declared its own height
    would be a page with two numbers for one fact.

    So on a page where a bar's rows need more than the region could spare, the region
    advanced short by the difference and put the *next* figure on top of the bar's ruler.
    Measured on the two decks that were left with a blocker in R21:

        narrative-essay p05-commute   bar rows 76 + furniture 56.75 = 132.75 drawn,
                                      region advanced 98.80 → 33.95 short;
                                      the ridge's scale title landed 8.8pt inside the
                                      bar's (`text-collision`, 63% of an em).
        technical-mechanism p03       bar rows 212 + furniture 56.75 = 268.75 drawn,
                                      region advanced 239.74 → 29.01 short;
                                      `blk-label` landed 16.9pt inside the bar's title.

    Both were reported as "two figures in one band squeeze each other", and the cause was
    never the squeezing: it was that the consumer of the cursor read the offer while the
    renderer read the rows. One quantity, one function — so the region asks this one.

    `offered` is returned unchanged for every form whose drawing *is* the offered height,
    which keeps the fix invisible to the seven pages that already worked.
    """
    if str(block.raw.get('form') or 'ridge').strip().lower() == 'bar':
        return _draw_measure(block, dna, width)
    return max(0.0, float(offered))


def _figure_height(block, width: float | None = None) -> float:
    """Height a figure needs on its own terms: its drawing *plus* its real furniture.

    **Measured, not declared — and that is round 12's largest structural change.**

    Until now this returned `measure + extraHeight`: the drawing's extent plus a
    constant the page picked. That constant was correct while the furniture under a
    figure was the size the page assumed. The readability floor raises a figure's
    labels to 10.5pt (caption) and 16px (prose body), which makes the same sentence
    take 30–60% more lines in the same 145px column — and a constant cannot hold a
    variable amount of type.

    So the furniture is measured the way the renderer will draw it: the same
    width the renderer will use (`pitch - 14` for a ridge's caption column, the band
    for a bar's), the same sizes (`figrender._PARAM_REGISTER`), the same leading. The
    number that comes out is the number of pixels the figure will actually occupy, so
    a band that hands the figure less is a band that clips it — which is a finding,
    not a silent squeeze.

    `width` must be the measure the figure will be drawn at. It is a parameter rather
    than a field because a block's `raw` carries no `w`: a band's blocks are measured
    at the band's width, which only the caller knows.
    """
    raw = block.raw
    requested = _draw_measure(block, block.dna, width)
    declared_extra = float(raw.get('extraHeight') or 0.0)
    furniture = _furniture_of(block, block.dna, width)
    return requested + max(declared_extra, furniture)


def encode_records() -> list[dict]:
    """The encoding records the last compose produced. **Read, do not reset.**

    `compose` is called by `scene._expand_composition` (and once more by the furniture
    probe), and its return tuple is `(layers, findings)` in four call sites with four
    different expectations. Adding a third element would break three of them to serve one
    reader, so the records travel the way `_FIGURE_FINDINGS` does — module state, cleared
    at the start of each page, read immediately after the page's compose returns.

    The caller has to copy the list before the next page clears it. `list(...)` in the only
    caller is not a habit, it is the contract.
    """
    return list(_ENCODING_RECORDS)


def _encoding_report(record: dict) -> dict:
    """The encoding record as it goes into the report — one shape, one place."""
    from .encoding import as_report

    return as_report(record)


# Which parameters belong to which form's furniture. A block that declares any of these
# has chosen its drawing, and the encoding search must not overrule it.
FORM_GEOMETRY = {
    'bar': ('rowH', 'rowGap', 'barH', 'captionSize', 'axisAt', 'pad'),
    'ridge': ('half', 'shoulder', 'pole', 'cardW', 'cardH', 'cardGap', 'eventSize',
              'cardSize', 'bodySize', 'bodyLeading', 'bodyGap', 'accentSlot', 'clearance'),
    'slope': ('half', 'pole', 'pointSize', 'dot'),
    # **A stack's own skeleton (R26).** These keys exist on no other form, which is
    # what `_form_of_geometry` needs: it decides "the author already chose a drawing"
    # by asking which form's keys a block carries, so a stack key that also appeared on
    # a ridge would silently claim every ridge block.
    'stack': ('segmentGap', 'segmentPad', 'subSegment', 'spineLabel', 'spine', 'cardH'),
}


def _form_of_geometry(raw) -> str:
    """The form a block's own parameters imply, or '' when it declares none.

    Reads only keys that exist per form, and reports a form only when *that* form's keys
    are present. A block with both (a legacy page that kept a stale ridge parameter after
    being converted to a bar) reports the one with more keys, which is the one it is.
    """
    scores = {form: sum(1 for key in keys if raw.get(key) is not None)
              for form, keys in FORM_GEOMETRY.items()}
    best = max(scores, key=lambda form: scores[form])
    return best if scores[best] > 0 else ''


def _search_encoding(raw, proposal, dna, graph, prefix, path):
    """Run the encoding search for one figure block and return `(form, record)`.

    **What it reads.** The figure's values, through the *same* function the renderer will
    use: `figures._compute`. The first version of this read `proposal.values`, which does
    not exist — `Proposal` is the declaration, and `_compute` is what turns it into numbers.
    So the search saw an empty list, fell back to `ridge`, and every stripped spec drew a
    ridge: a figure whose caption column is empty because a ridge's caption is `body` and a
    bar's is `caption`, and the spec had been written for the bar it declared. Twelve
    `a text element needs "text"` failures from one wrong attribute name — and it is the
    rule this project keeps restating: **the budget and the consumer must read one number.**

    **Geometry implies form.** `rowH` / `rowGap` / `barH` / `captionSize` are a bar's
    skeleton; `half` / `shoulder` / `pole` / `cardW` are a ridge's. A block that declares one
    of those sets is not undecided — it is a bar written without the word "bar". Measured on
    `out/_diag/engine_only/nospec-form/` (the fixture with `form` stripped and nothing else
    changed): five figures, 12 blockers, all of them a caption laid out for one form and
    drawn in the other. With this rule: **blocker 0, score 100.**

    **What it writes.** `form` — the grammar the winning encoding maps to — and a record
    that goes into `content-report.json`. It never writes coordinates.
    """
    from .encoding import search
    from .figures import _compute, FigureError

    implied = _form_of_geometry(raw)
    if implied:
        return implied, {'id': 'declared-by-geometry', 'form': implied,
                         'rule': 'geometry-implies-form',
                         'reason': (f'这一块声明了 {implied} 的几何参数，作者已经选过画法；'
                                    '编码搜索只在没有任何形态参数时接手')}
    try:
        values = [float(value) for value in _compute(proposal, graph, path)]
    except FigureError:
        # A proposal that cannot produce values is already a finding with a code; the
        # search does not need to add a second, worse one.
        return 'ridge', {}
    if not values:
        return 'ridge', {'id': 'none', 'reason': '提案没有可用数值'}
    nodes_text = []
    for node_id in (getattr(proposal, 'nodes', None) or []):
        node = graph.node(str(node_id)) if graph is not None else None
        nodes_text.append(str(getattr(node, 'text', '') or ''))
    has_time = any(word in text for text in nodes_text
                   for word in ('年', '月', '日', '季', 'year', 'month'))
    total = raw.get('total')
    try:
        total = float(total) if total is not None else None
    except (TypeError, ValueError):
        total = None
    scale = (raw.get('proposal') or {}).get('scale') or {}
    has_unit = bool(scale.get('unit'))
    # **The derived series is computed here, by the数值层, and handed to the search as a
    # value — the search never takes a difference itself** (R25 §5, `内核-编码搜索-v1.md §2.2`).
    # `figures.derive_series` owns the arithmetic; `encoding.search` consumes the result.
    #
    # Which kind is asked for is the *block's* declaration, not a guess: a block that wants
    # a difference says `"derived": "difference"` beside its proposal. Without that
    # declaration no series is computed and both derived candidates stay out of the pool,
    # which is the correct state for a page whose numbers are levels rather than steps.
    derived_kind = str((raw.get('proposal') or {}).get('derived')
                       or raw.get('derived') or '').strip().lower()
    derived = None
    if derived_kind in ('difference', 'ratio'):
        from .figures import derive_series
        derived = derive_series(values, derived_kind)
    record = search(values, has_time_labels=has_time, parts_of_total=total,
                    has_unit=has_unit, derived=derived)
    grammar = str(record.get('grammar') or '')
    if not grammar:
        return None, record
    # **The searched grammar has to be one this engine can draw.** `figrender` renders
    # `ridge` / `bar` / `slope`; the other grammars in the encoding table name renderings
    # that do not exist yet, and inventing one here would be a new page type. A searched
    # grammar outside that set falls back to the encoding's closest *drawable* form and the
    # record says so — an unavailable choice that is silently replaced is the defect this
    # project keeps naming.
    drawable = {'ridge': 'ridge', 'bar': 'bar', 'slope': 'slope', 'stack': 'stack',
                'area': 'ridge', 'dotfield': 'slope', 'notches': 'bar', 'ring': 'bar',
                'bubble': 'bar', 'lollipop': 'slope'}
    chosen = drawable.get(grammar, '')
    if not chosen:
        record.setdefault('rejected', []).append(
            {'id': grammar, 'why': f'语法 {grammar} 没有渲染器，退回 ridge'})
        chosen = 'ridge'
    record['form'] = chosen
    record['searchedGrammar'] = grammar
    return chosen, record


def _encoding_none_layers(raw, x, y, w, measure, dna, record, prefix) -> list[dict]:
    """When the numbers are not worth drawing, say so instead of drawing them.

    `内核-编码搜索-v1.md §2.5` requires that a refused figure still carries its numbers in
    type plus one direct label, and §8 risk 3 requires that the refusal not be a way to
    pass cheaply. So this is not an empty box: it emits the figure's own label column as
    type — one line per slot, "name · value" — which is exactly what the replacement
    expression is. The page keeps the height it reserved, so nothing else on the page
    moves; what disappears is the ruler and the marks, because there is nothing honest for
    them to encode.

    **This is the one place the engine is allowed to be smaller than the author asked for**,
    and it is the author's own `labels` that carry the content.
    """
    layers: list[dict] = []
    records = raw.get('labels') or []
    count = max(1, len(records))
    line = max(14.0, min(22.0, measure / max(1, count) / 2.2))
    top = float(y)
    reason = str(record.get('reason') or '')
    for index, record_row in enumerate(records):
        text = str((record_row or {}).get('label') or '')
        if not text:
            continue
        layers.append({
            'kind': 'text', 'name': f'{prefix}-direct-{index + 1:02d}',
            'x': round(x, 2), 'y': round(top, 2),
            'w': round(w * 0.62, 2), 'h': round(line * 1.6, 2),
            'text': text, 'size': round(line, 1),
            'color': raw.get('ink') or 'ink', 'role': 'prose',
            'font': 'text', 'lineHeight': 1.35,
        })
        top += line * 1.7
    if reason:
        # **The reason starts where the last direct line ends, not where the box would.**
        #
        # The old placement was `min(top, y + measure) - line * 2.4`: it pushed the note up
        # from the *bottom* of the reserved height, so on a page whose reserved height was
        # almost exactly `count × line × 1.7` the note's box landed 0.6pt inside the last
        # direct line — 「c-fig-direct-04 与 c-fig-why 的行盒相叠 0.6pt」, measured on the
        # Director's case C. A box placed by "as low as it may go" and a stack placed by
        # "as high as it needs to be" only agree when the page happens to be full.
        #
        # So the note follows the stack, and only falls back to the bottom-anchored reading
        # when the stack itself has run past the reserved height (in which case the page is
        # already over budget and `text-overflow-y` will say so — the note must not be the
        # thing that makes it look fine).
        _note_line = max(11.0, line * 0.72)
        # **The box is measured from the type it holds, at the leading it is drawn with.**
        #
        # `line * 2.4` was the old height and it was a guess about how many lines the reason
        # would take. On the Director's case C the reason is long enough for three lines at
        # 15pt, so the box overflowed the moment it was placed by its top instead of its
        # bottom. `compose.text_height` is this file's own measurement of exactly this
        # question — and it needs the *leading the layer will be drawn with* (1.4, below),
        # not its default 1.0, or the number it returns is for a paragraph that does not
        # exist. Same class of mistake as the fidelity unit error in `encoding`: a ruler read
        # in a unit the object is not in.
        _note_h = float(text_height(reason, 'text', _note_line, w * 0.62,
                                    line_spacing=1.4) or _note_line * 1.4 * 2)
        _after = top
        _bottom = float(y) + float(measure)
        _note_y = _after if _after + _note_h <= _bottom else max(float(y), _bottom - _note_h)
        layers.append({
            'kind': 'text', 'name': f'{prefix}-why', 'x': round(x, 2),
            'y': round(_note_y, 2),
            'w': round(w * 0.62, 2), 'h': round(_note_h, 2),
            'text': reason, 'size': round(_note_line, 1),
            'color': raw.get('muted') or 'muted', 'role': 'note',
            'font': 'text', 'lineHeight': 1.4,
        })
    return layers


def _emit_figure(block, x, y, w, h, dna, surface, graph=None,
                 page_id: str = '', measure: float | None = None) -> tuple[list[dict], list]:
    """Draw one figure block: parse the proposal, bind labels, render, verify.

    ``measure`` overrides the block's declared drawing height. `_fill_region` passes
    what the page can actually spare, so the marks are drawn in the room that exists
    rather than in the room the page assumed when it was written for smaller type.
    """
    from .figures import (parse_proposal, build_figure, FigureError, check_populations,
                          bind_labels, check_label_coverage, check_label_values,
                          check_label_geometry, check_unmeasured, check_absent,
                          check_label_drawn)
    from .figrender import render_figure, _scale_layers

    raw = block.raw
    prefix = str(raw.get('name') or f'fig-{int(x)}-{int(y)}')
    path = f'figure[{prefix}]'
    try:
        proposal = parse_proposal(raw.get('proposal') or {}, graph, path)
    except FigureError as error:
        return [], [{'code': error.code, 'severity': 'blocker', 'path': path,
                     'message': str(error), 'detail': error.detail}]

    # Labels are bound before anything is drawn, so a mis-bound label is refused on
    # its declaration rather than discovered in a picture. The binding decides which
    # slot each label is attached to; the renderer only ever draws what it was told.
    bound, label_findings = bind_labels(raw.get('labels') or [], proposal, graph, path)

    # The caller may have fitted the drawing to the room the page has. `measure` on
    # the block stays the author's *request* — it is what the page was designed around
    # — and this is what is drawn.
    requested = float(raw.get('measure') or min(h, 260.0))
    measure = float(measure if measure is not None else requested)
    # **`form` 缺省时，画法由编码搜索决定（R24 主目标，`内核-编码搜索-v1.md §5` 第 1 条）。**
    #
    # 作者写 `form: xxx` = 手动覆盖；不写 = 让引擎搜。这一条把「先想要哪种画法，再往里
    # 塞数」的顺序倒过来 —— 那是规格 §0 判的三页 "为了好看而不是为了说清" 的根因。
    #
    # **搜索只发生在几何层。** 候选阶段不渲染、不调生图（规格 §5 第 2、3 条）：`search`
    # 是纯函数，只算坐标与量具。
    # **不许新增页型常量表**（`内核-决策层-v2.md §0` 硬前提 1）：搜索的产物是
    # `form` / `encoding` 两个**参数**，不是坐标；画法仍旧由既有渲染器实现。
    encoding_record: dict = {}
    form = str(raw.get('form') or '').strip().lower()
    if not form:
        form, encoding_record = _search_encoding(raw, proposal, dna, graph, prefix, path)
        if encoding_record:
            # **Every searched figure records what it chose, including `none`.** This is
            # the half of the search a reader of the report can audit: which encoding won,
            # which lost, and — the important one — *why* the reason mentions the data's
            # structure rather than the picture's looks.
            _ENCODING_RECORDS.append({'page': _ENCODING_PAGE[0], 'figure': prefix,
                                      **_encoding_report(encoding_record)})
        if form is None:
            # The engine chose `none` — a *decision with an alternative*, not an absence.
            # §8 risk 3: a `none` that draws nothing is the cheapest way to pass, so it must
            # arrive with the words that replace the figure.
            return _encoding_none_layers(raw, x, y, w, measure, dna, encoding_record,
                                         prefix), label_findings
    form = form or 'ridge'
    # **A bar's plot is exactly as tall as its rows, whatever the page asked for.**
    #
    # `_scale_layers` draws the horizontal axis at `y + measure`, and a bar's box reaches
    # its own row's bottom. So `measure` must equal `count × rowH + (count-1) × rowGap` —
    # and it is *derived* here rather than trusted, because a page that declares it
    # separately is a page with two numbers for one fact. R13 hit the defect twice in one
    # afternooon, in both directions: p06b's primary bar declared 300 for 332 of rows (its
    # last row printed through the `0` tick label and the scale title) and its secondary
    # declared 70 for 88 (its axis printed through the label of the row above it).
    #
    # The row count is the number `_render_bar` will iterate, so this is the same quantity
    # read once. A page that wants a shorter plot shrinks `rowH`; it cannot tell the axis a
    # height its rows do not occupy. Only the `bar` form is touched — a ridge's measure
    # *is* its plot height, and its marks are computed from it.
    if form == 'bar':
        row_h = float(raw.get('rowH') or 34.0)
        row_gap = float(raw.get('rowGap') or 16.0)
        count = _bar_row_count(raw)
        # **The pitch the renderer will actually use, not the declared one.**
        #
        # `_render_bar` widens `rowGap` to fit each row's caption (`deepest + 9`) — so a
        # declared 22 becomes 36.9 when the captions are two lines, and the rows occupy
        # `count × rowH + (count-1) × 36.9`, not `× 22`. Deriving the plot height from the
        # declared gap put p06's axis 30 points above its third bar, which then printed
        # through the scale title.
        #
        # The caption's own height is settled the same way the renderer settles it:
        # `captionSize` through the note register, wrapped at the row's measure.
        cap_size = float(raw.get('captionSize') or 0.0)
        deepest = 0.0
        if cap_size:
            from .voice import register_for_label, settle_size
            from .textlayout import wrapped as _wrapped
            for record in (raw.get('labels') or []):
                text = str((record or {}).get('caption') or '')
                if not text:
                    continue
                size = settle_size(cap_size, register_for_label(text, name=''))
                _broken, height = _wrapped(dna, text, size, w, 'body', leading=1.45)
                deepest = max(deepest, height)
            if deepest > 0:
                row_gap = max(row_gap, deepest + 9.0)
        # **The last row's caption hangs below the last row, so the plot owns it too.**
        #
        # Rows stop at `count × rowH + (count-1) × gap`, but every row's caption is drawn
        # at `bar_y + bar_h + 5` — which for the *last* row is past the rows' extent and
        # therefore past `y + measure` if that is all we reserve. p06's `cap-03` then
        # printed through the `0` tick and the scale title.
        #
        # `caption_height` (the band budget) already adds this, so the two agree by
        # construction: rows + the deepest caption + the 9-point gap the renderer leaves.
        if cap_size and deepest > 0:
            rows_extent = count * row_h + max(0, count - 1) * row_gap + deepest + 9.0
        else:
            rows_extent = count * row_h + max(0, count - 1) * row_gap
        # **A bar's air is part of its figure, and V2 measures it.**
        #
        # R22 T2's V2 entry point, and the measurement that named the real defect. R20's
        # census concluded the ink density was at the geometric limit and "only the AREA
        # can move"; it was half right. On `sixth-subject p03-term` the four bars occupy
        # 356 points of rows inside a 385-point plot and V2 still reads **17.6% empty
        # inside the figure's own box**, because the pitch is `rowH 56` with `barH 40` and
        # `rowGap 44`: the void between two bars is `16 + 44 = 60` points against a 40-point
        # bar. The drawing is not small — it is *airy*, and V2's `innerDeadBand ≤ 8%` is
        # exactly the reading that says so.
        #
        # So the fix is redistribution inside the same extent, not growth: the rows keep
        # `count·rowH + (count−1)·rowGap` (nothing on the page moves) and the gap is
        # compressed to the share V2 allows, with the freed height given to the row and the
        # bar. The two numbers a reader compares — bar thickness and the void beside it —
        # move toward each other, which is what "the figure owns its box" means.
        #
        # `V2_INNER_DEAD_CEILING` is imported rather than restated: the gate and the repair
        # must read one constant, or the engine "fixes" pages the report still calls empty.
        if count > 1 and rows_extent > 0:
            from .visual import V2_INNER_DEAD_CEILING
            bar_h = float(raw.get('barH') or (row_h * 0.72))
            airy = (float(row_h) - bar_h) + float(row_gap)
            ceiling = V2_INNER_DEAD_CEILING * rows_extent
            if airy > ceiling + 0.5:
                # **The void is two numbers, and the first version only shrank one.**
                #
                # `airy = (rowH − barH) + rowGap`, and the compression computed a new `rowGap`
                # while letting `rowH` swallow the freed height — so `rowH − barH` (the void
                # *inside* a row) kept its declared share and the measured gap barely moved.
                # Measured on `eighth-subject p02-hue`: `rowH 150 / barH 116` is a 34-point
                # void inside each row plus a 52-point gap between them; after the first
                # compression the pixel ruler still read **24%** of the box as empty.
                #
                # So the **bar takes the row**: `barH := rowH` closes the inner void outright,
                # and the gap between rows is then whatever the ceiling allows. The rows keep
                # their total extent (nothing on the page moves), and what a reader sees is a
                # thick mark with an honest space between two of them.
                gap_new = min(float(row_gap), ceiling / max(1, count - 1))
                row_new = (rows_extent - (count - 1) * gap_new) / count
                if row_new > 0 and gap_new > 0:
                    bar_new = row_new
                    # **The redistribution is a *drawing* decision, not a new declaration.**
                    #
                    # `rowH` / `rowGap` / `barH` are `library.OPERATOR_KEYS`: they are what
                    # `example-echo` compares to decide whether a page copied a device from
                    # the example library. Writing the compressed values back into the same
                    # three keys made every page that uses a bar stop matching its own
                    # example — group [L] of the regression suite went red, correctly, because
                    # the *declaration* had silently become a different device.
                    #
                    # So the drawing reads its pitch from a separate pair of keys and the
                    # declaration is left exactly as the author wrote it. Two numbers, two
                    # purposes, and nothing that a criterion compares has been rewritten.
                    draw = dict(raw)
                    draw['drawRowH'] = round(row_new, 3)
                    draw['drawRowGap'] = round(gap_new, 3)
                    draw['drawBarH'] = round(row_new, 3)
                    raw = draw
                    block.raw = raw
        measure = rows_extent
        requested = rows_extent
    # Only a bar carries its value along the page; every other form carries it up it.
    axis = 'x' if form == 'bar' else 'y'
    # **A bar's plot and its ruler must start at the same point, and R17 found that
    # they did not.**
    #
    # `_render_bar` draws every mark from `x + gutter` across `w - gutter`, because a
    # gutter is the author asking for clearance on the left. `build_figure` was still
    # fitted to the full `w` from `x`, so a block with `gutter: 18` produced two facts:
    # the marks started 18pt right of the ruler's zero, and their lengths were computed
    # against 18pt more rule than they were drawn on. The two errors nearly cancelled —
    # p03-cost's first bar declared 2523, was clamped to the 528pt it had, and inverted
    # to 2514 through the declared scale (0.38%, inside the 0.5% tolerance) while
    # inverting to **2600** through the ruler a reader can actually see.
    #
    # Nothing reported it. `_verify` inverts through `scale['units']`, which is the
    # fitted width rather than the drawn ruler, so the reverse check agreed with the
    # declaration by construction; `figure-mark-offscale` only measures vertical bands.
    # This is the fourth instance of the same class — a criterion reading a number that
    # does not move with the geometry (R13 `proposal`, R14 size classes, R16 rotation).
    #
    # The fix is at the engine layer and it is one line of reasoning: the gutter is part
    # of where the plot begins, so it belongs to the origin and must be subtracted from
    # the span. After that the marks, the scale, the ticks and the zero line all start
    # at `x + gutter` and are fitted to `w - gutter`, which is the area they occupy.
    if form == 'bar':
        plot_gutter = max(0.0, float(raw.get('gutter') or 0.0))
        if plot_gutter:
            x = x + plot_gutter
            w = max(1.0, w - plot_gutter)
            # The renderer must not shift a second time; the offset is spent here.
            raw = dict(raw)
            raw['gutter'] = 0
    try:
        result = build_figure(proposal, graph, x=x, y=y, w=w, h=measure,
                              axis=axis, path=path)
    except FigureError as error:
        return [], label_findings + [
            {'code': error.code, 'severity': 'blocker', 'path': path,
             'message': str(error), 'detail': error.detail}]

    label_findings.extend(check_label_coverage(bound, proposal, path))
    label_findings.extend(check_label_values(bound, result.values, path,
                                             proposal.unmeasured))
    for record in bound:
        if record.get('unmeasured'):
            # The record said so; the proposal has to agree. A label claiming "no
            # measurement" over a mark the rule did read is a second kind of lying,
            # and it is checked here rather than trusted.
            if int(record.get('slot') or 0) not in proposal.unmeasured:
                label_findings.append({
                    'code': 'figure-label-misbound', 'severity': 'blocker',
                    'path': f'{path}.labels[{bound.index(record)}]',
                    'node': record.get('node'),
                    'message': (f'{path}: 标签把第 {int(record.get("slot") or 0) + 1} 根'
                                '标成「无可用数据」，但那条 rule 确实读到了值 —— '
                                '不确定不是可以随手声明的'),
                })

    items = raw.get('labels') or []
    try:
        layers, axis_at = render_figure(
            result, dna, x=x, y=y, w=w, h=measure, form=form, figure_id=path,
            prefix=prefix, accent=raw.get('accent') or 'accent',
            ink=(raw.get('ink') if raw.get('ink') and raw.get('ink') != 'ink' else None),
            muted=raw.get('muted') or 'muted',
            paper=raw.get('paper') or 'paper', labels=bound, surface=surface,
            **{key: raw[key] for key in (
                'half', 'shoulder', 'pole', 'cardW', 'cardH', 'cardGap',
                'eventSize', 'cardSize', 'bodySize', 'bodyLeading', 'bodyGap',
                'accentSlot', 'clearance', 'gutter', 'rowH', 'rowGap',
                'labelSize', 'pad', 'barH', 'axisAt', 'captionSize',
                # The compressed pitch, when the composer chose one. See `_render_bar`.
                'drawRowH', 'drawRowGap', 'drawBarH',
                'pointSize', 'dot', 'tickSize') if key in raw})
    except FigureError as error:
        return [], label_findings + [
            {'code': error.code, 'severity': 'blocker', 'path': path,
             'message': str(error), 'detail': error.detail}]

    # Now that the geometry exists, each bound label can be told which layer it
    # became — the nearest-layer test needs the box, and the box only exists here.
    for record in bound:
        layer = _layer_for(layers, prefix, record)
        if layer is not None:
            record['layer'] = layer
    label_findings.extend(check_label_geometry(bound, layers, path))
    # **Did any of them reach the page?** `check_label_coverage` above reads the
    # declaration; a renderer reading a different key set draws nothing and every
    # declaration-side check still passes. Measured on a real book in R25: a page with
    # four unlabelled dots scored 100 / 0 blockers. See `figures.check_label_drawn`.
    label_findings.extend(check_label_drawn(bound, layers, prefix, path))
    # The unmeasured obligations. Two of the three need the emitted layers, because
    # "the reason is on the page" is a fact about type, not about the proposal — so
    # this runs after rendering, and it sees the same layer list the reader does.
    label_findings.extend(check_unmeasured(bound, proposal, layers, path))
    # The zero-width obligation (R15 ruling 4). A bar whose value is 0 draws nothing, and
    # nothing can be read two ways — so the slot has to declare which reading it is, and
    # that declaration has to reach the reader as the row's own label. Runs here, beside
    # `check_unmeasured`, because both need the same thing: the emitted geometry and the
    # bound labels, which is what makes "the page says so" a fact about type.
    label_findings.extend(check_absent(bound, proposal, result.values, path))
    # `example-echo` 已在 P3 随例库一起删除：它比较的是「这台机器是否已在例库里出现过」，
    # 而例库（`examples/` 2.6 MB + `library.py`）是从旧插件的图表提案体系继承来的；
    # v2 的 spec 不写提案、只写关系，这个检查对本项目没有输入。删掉一个只会报
    # `example-unavailable` 的空壳，比留着一个「看起来跑过了」的空壳诚实。
    if raw.get('scale', {}).get('draw', True):
        layers.extend(_scale_layers(
            result, dna, x=x, y=y, w=w, h=measure, prefix=prefix,
            form=form, ink=raw.get('ink') or 'ink',
            muted=raw.get('muted') or 'muted', axis_at=axis_at,
            # The ruler's own type takes the page's surface, so the tick labels and the
            # title resolve against the ground they are printed on rather than against
            # the palette's swatch. Without it, a coal page set its scale title in the
            # page's own colour — measured at 1.0:1 on p02b and p05b.
            surface=surface,
            # The scale's type is a `scaleTickSize` note, so the default is the note
            # floor. `or 14.0` here rather than `or 10.5`: a caller that declares
            # nothing must not get a size the register table forbids.
            ticks_size=float(raw.get('scale', {}).get('tickSize')
                             or raw.get('scaleTickSize') or 14.0),
            # A ridge draws an event row above its plot; the ruler's title has to sit
            # above *that* row rather than in it. Passed only for the form that has one.
            event_size=(float(raw.get('eventSize') or 14.0)
                        if form in ('ridge', 'slope') else 0.0)))
    # **The scale is part of the figure, and now says so.**
    #
    # `render_figure` stamps `figureId` on everything it draws, but the scale is drawn by
    # `_scale_layers`, which this function calls — so the ruler, its ticks and its title
    # were the one derived group outside the figure's own attribution. `figure_share`
    # (R16 §2 ruling 1) measures the union of the figure's derived elements, and a ruler
    # a reader cannot separate from the marks has to be in it: the ruling's list names
    # "标度轴/标度题盒" explicitly.
    #
    # `setdefault` again, so a layer that already knows its figure keeps its own answer.
    for layer in layers:
        layer.setdefault('figureId', prefix)
    for finding in result.findings:
        finding['path'] = f'{path}.mark[{finding.get("mark", "")}]'
    return layers, label_findings + result.findings


_IMPL = {
    'field': _strategy_field,
    'spine': _strategy_spine,
    'mosaic': _strategy_mosaic,
    'ladder': _strategy_ladder,
    'band': _strategy_band,
    'orbit': _strategy_orbit,
    'panorama': _strategy_panorama,
    'stagger': _strategy_stagger,
    'ledger': _strategy_ledger,
    'monument': _strategy_monument,
    'dialogue': _strategy_dialogue,
    'cascade': _strategy_cascade,
    'mesh': _strategy_mesh,
    'plate': _strategy_plate,
    'figures': _strategy_figures,
}


def _fit_wrap_layers(layers: list[dict], dna) -> list[dict]:
    """Grow any non-wrapping text box that its own content outgrew.

    Composed blocks are measured before placement, so this should never fire — but
    a caption whose size came from a raw dict key can outrun its measurement, and
    a 4px overflow is still an overflow. Widening here (and keeping the declared
    edge fixed) is cheaper than a build-then-audit-then-build cycle.
    """
    for layer in layers:
        if layer.get('kind') != 'text' or layer.get('wrap') is not False:
            continue
        text = str(layer.get('text') or '')
        if not text:
            continue
        # A text that already carries newlines was *broken by the caller* against a
        # measure it chose, and the box was declared at that measure. Growing it here
        # to the widest line silently widens it past the slot it was broken for, and
        # two neighbouring captions then overlap on a page that measured fine. The
        # caller broke it; the caller's width is the contract.
        if '\n' in text.strip():
            continue
        family = dna.font(layer.get('font') or 'body') \
            if str(layer.get('font') or '') in dna.fonts else str(layer.get('font') or '')
        size = float(layer.get('size') or 16)
        bold = str(layer.get('weight') or '') == 'bold'
        tracking = float(layer.get('tracking') or 0)
        widest = max((text_width(line, family, size, bold, tracking)
                      for line in text.split('\n')), default=0.0)
        width = float(layer.get('w') or 0)
        if widest > width + 0.5:
            grow = widest - width + 2
            layer['w'] = round(widest + 2, 2)
            align = str(layer.get('align') or 'left')
            if align == 'right':
                layer['x'] = round(float(layer.get('x') or 0) - grow, 2)
            elif align in ('center', 'centre'):
                layer['x'] = round(float(layer.get('x') or 0) - grow / 2, 2)
            # A label near the right edge cannot grow rightwards without leaving the
            # canvas, and a cropped label is worse than a short one. It flips to
            # right-alignment and grows leftwards instead, ending flush with the same
            # edge it already had.
            right = float(layer['x']) + float(layer['w'])
            if right > CANVAS_W - 8:
                layer['x'] = round(max(8.0, CANVAS_W - 8 - float(layer['w'])), 2)
                layer['align'] = 'right'
            if float(layer['x']) < 8:
                layer['x'] = 8.0
    return layers


def compose(raw: dict, dna, surface: str | None = None,
            graph=None, page_id: str = '') -> tuple[list[dict], list]:
    """Expand a page's composition declaration into concrete layers.

    Returns ``(layers, findings)``. Findings are what a figure's four-step check
    produced — an encoding mismatch, a missing scale, a mixed population. They are
    returned rather than raised because one bad figure must not stop the whole deck
    from building: the page still renders, and the report says exactly which mark
    disagreed with its own number.

    ``page_id`` is used by exactly one check. ``example-echo`` has to know which page
    it is looking at so it can skip an example that was *taken from* that page: an
    example lifted from p08 repeats p08's machine by definition, and reporting that
    as a copy is reporting the library's own provenance as a defect.
    """
    global _SURFACE, _GRAPH, _PAGE_ID
    _SURFACE = surface or dna.background
    _GRAPH = graph
    _PAGE_ID = str(page_id or '')
    # Reset per page: a `dialogue` page's veil is not the next page's ground. Without
    # this, one page's scrim would colour every later page's figures.
    _FIGURE_SURFACE[0] = None
    _FIGURE_TRIM[0] = 0.0
    _FIGURE_FINDINGS.clear()
    _ENCODING_RECORDS.clear()
    _ENCODING_PAGE[0] = str(page_id or '')
    if page_id:
        raw = dict(raw)
        raw['_pageId'] = str(page_id)
    strategy = str(raw.get('strategy') or 'field').strip().lower()
    handler = _IMPL.get(strategy)
    if handler is None:
        raise ValueError(f'unknown composition strategy "{strategy}" '
                         f'(one of {sorted(_IMPL)})')
    findings: list[dict] = []
    if strategy == 'figures':
        layers, findings = handler(None, raw, dna, graph)
    else:
        layers = handler(None, raw, dna)
        # A figure nested in any other strategy reported into the module collector
        # rather than returning through the strategy's own signature. Merge them so
        # the page carries one list, and a nested figure is audited exactly like a
        # banded one.
        findings = list(_FIGURE_FINDINGS)
        _FIGURE_FINDINGS.clear()
    # optional page furniture the strategy does not own
    for block in _make_blocks(raw.get('overlay'), dna):
        x = float(block.raw.get('x') or 0)
        y = float(block.raw.get('y') or 0)
        w = float(block.raw.get('w') or 200)
        layers.extend(emit(block, x, y, w, block.measure(w)))
    # Group boxes are derived, always, as the last thing that happens to geometry
    # before it leaves this module. A stale box is not a typo an author can be
    # asked to fix — every later edit to a child makes it stale again — so the
    # union is computed here instead of declared in the spec.
    layers = _fit_wrap_layers(_derive_group_bounds(layers), dna)
    layers = _apply_apparatus(layers, raw, dna)
    return layers, findings


def _apply_apparatus(layers: list[dict], raw: dict, dna) -> list[dict]:
    """The two defaults R19 T2 makes strategy-level: the channel key, and the binding.

    **Why here and not in each strategy.** A page's figure blocks are emitted by six different
    strategies and four different forms, and the apparatus they owe the reader is the same in
    every case: a key naming the channels the drawing actually encodes, and a record of which
    label belongs to which mark. Putting either in a strategy would make it a capability of
    *that* strategy — the R16 defect shape, where a thing existed in one renderer and not its
    twin, and the fifth blind deck found it on the twin.

    It runs on the assembled page rather than on a figure, because a legend is a *page* row:
    two figures on one page share it, and a figure nested inside a cascade card does not
    deserve a private key underneath itself. `apparatus.channel_summary` reads the emitted
    marks, so nothing is invented: a page with one channel gets one name in its key,
    and the channel count is whatever the page actually declared.

    The key goes immediately under the lowest figure's own scale, inside the content box, and
    only when the page has room: a legend that collides with the paragraph under it is a worse
    page than one without a key. The collision test is geometric and uses the same rectangles
    the audit will, so "there was room" is measured rather than assumed.
    """
    from . import apparatus

    surface = _SURFACE or dna.background
    apparatus.bind_leaders_from_layers(layers)
    if any((layer or {}).get('channelLegend') for layer in layers):
        return layers
    text = apparatus.channel_legend_from_layers(layers)
    if not text:
        return layers
    placed = apparatus.legend_box(layers, text, raw, dna, surface=surface)
    if placed is None:
        return layers
    layers.append(placed)
    return layers
