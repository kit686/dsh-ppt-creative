"""Typography Art Direction: eight roles, real optical behaviour, CJK first.

V2 let a page say ``size: 54`` and picked a family from a role name. That produces
type that fits; it does not produce type that has been *designed*. The difference
is not a bigger number — it is that every role has its own family, weight, tracking,
leading, case, and colour weight, and that the numbers came from typography rather
than from "what fit".

So this module owns three things.

**The role system.**  ``display / headline / subheading / body / data / label /
caption / footnote`` map to (family role, type step, tracking, leading, weight,
colour role). A page asks for a role, not for a size, and the deck's scale decides
the size. That is what keeps two pages in the same key.

**Optical corrections.**  Tracking is a function of size, not a constant: display
type needs negative tracking to stop looking loose, 11px labels need positive
tracking to stop looking mushy. Leading tightens as size grows. Numeral+unit pairs
are set at two sizes with the unit optically aligned to the numeral's cap height —
"415 TWh" set in one size is the tell of a machine that cannot see.

**Spatial typography.**  Vertical CJK columns, rotated labels, and text filled with
a photograph (a real ``<a:blipFill>`` inside the run properties, so the glyphs stay
selectable and the fill stays editable). These are the moves that turn a heading
into a designed object.
"""

from __future__ import annotations

import math
import re

from .measure import line_height, measure_block, text_width

# The design canvas, for the bounds a numeral pair must respect. Importing the
# constant rather than retyping 1280: the numeral layout and the canvas must not be
# able to disagree about where the page ends.
from .common import CANVAS_W as _CANVAS_W

# --------------------------------------------------------------- role spec ---
#
# ``step`` indexes into ``dna.type_scale`` (largest first). Steps are chosen so the
# eight roles occupy five distinct bands: display 0-1, headline 2-3, subheading 4,
# body 7-8, data 1-2, label 11-12, caption 12, footnote 13. Never eight sizes: a
# deck needs *bands*, not a ladder of twelve.

ROLE_SPEC = {
    'display':    {'family': 'display',    'step': 0, 'weight': 'bold',
                   'leading': 1.02, 'case': 'none', 'colour': 'foreground'},
    'headline':   {'family': 'headline',   'step': 3, 'weight': 'bold',
                   'leading': 1.10, 'case': 'none', 'colour': 'foreground'},
    'subheading': {'family': 'subheading', 'step': 5, 'weight': 'regular',
                   'leading': 1.24, 'case': 'none', 'colour': 'foreground'},
    'body':       {'family': 'body',       'step': 8, 'weight': 'regular',
                   'leading': 1.68, 'case': 'none', 'colour': 'foreground'},
    'data':       {'family': 'data',       'step': 1, 'weight': 'bold',
                   'leading': 0.94, 'case': 'none', 'colour': 'foreground'},
    'label':      {'family': 'label',      'step': 11, 'weight': 'regular',
                   'leading': 1.30, 'case': 'upper', 'colour': 'muted'},
    'caption':    {'family': 'caption',    'step': 12, 'weight': 'regular',
                   'leading': 1.45, 'case': 'none', 'colour': 'muted'},
    'footnote':   {'family': 'footnote',   'step': 13, 'weight': 'regular',
                   'leading': 1.40, 'case': 'none', 'colour': 'muted'},
}

# Units that pair with a numeral and must be set smaller. Order matters: longer
# tokens first, or "TWh" would match "Wh".
_UNITS = ('TWh', 'GWh', 'MWh', 'kWh', 'pp', 'px', 'GB', 'TB', 'MB', 'ms', 'µs',
          '亿美元', '万亿元', '亿元', '万人', '万个', '万', '亿', '倍', '年', '月',
          '%', '×', 'x', 'B', 'M', 'K', 'k', '°', '‰', 'pp.')

_NUM_TAIL = re.compile(r'^([\d\s.,+\-~–—]*\d)\s*([^\d]*)$')


# ------------------------------------------------------------------ helpers ---

def _family(dna, role: str) -> str:
    spec = ROLE_SPEC.get(role) or ROLE_SPEC['body']
    return dna.font(str(spec['family']))


def _latin(dna, role: str) -> str:
    """The Latin face for a role: from ``fontsLatin`` when the DNA has it."""
    spec = ROLE_SPEC.get(role) or ROLE_SPEC['body']
    latin = (dna.raw or {}).get('fontsLatin') or {}
    return str(latin.get(str(spec['family'])) or dna.font(str(spec['family'])))


def _step_size(dna, step: int) -> float:
    scale = dna.type_scale or [24]
    return float(scale[max(0, min(int(step), len(scale) - 1))])


def optical_tracking(size: float) -> float:
    """Tracking in px, as a function of size — the correction designers apply by eye.

    Display type set at default tracking looks loose because the counters are
    already large; 11px labels look mushy because the stems are one pixel wide. So
    tracking runs from strongly negative at 200px to positive at 11px, crossing zero
    around 36px.
    """
    size = max(1.0, float(size))
    em = -0.028 * math.log(max(size, 8.0) / 36.0) - 0.004
    return round(em * size, 2)


def optical_leading(size: float, base: float = 1.68) -> float:
    """Leading tightens as type grows: 1.68 em at body size, ~1.0 at display."""
    size = max(1.0, float(size))
    if size >= 120:
        return 0.96
    if size >= 80:
        return 1.02
    if size >= 56:
        return 1.08
    if size >= 40:
        return 1.16
    if size >= 28:
        return 1.28
    if size >= 20:
        return 1.46
    return base


def split_numeral(text: str) -> tuple[str, str]:
    """'415 TWh' -> ('415', 'TWh'); '71.7%' -> ('71.7', '%').

    Kept separate because a unit set at the numeral's size dominates it: the eye
    reads "TWh" as the number's loudest glyph. Real data typography sets the unit
    at 30–40% and hangs it at the numeral's cap height.
    """
    raw = str(text or '').strip()
    match = _NUM_TAIL.match(raw)
    if not match:
        return raw, ''
    number, tail = match.group(1), match.group(2).strip()
    if not tail:
        return number, ''
    for unit in _UNITS:
        if tail.lower() == unit.lower() or tail == unit:
            return number, tail
    return number, tail


def display_fit(text: str, dna, role: str, width: float, height: float,
                *, max_size: float | None = None, min_size: float = 20.0,
                max_lines: int = 0) -> float:
    """Largest size at which ``text`` fills ``width`` x ``height`` as display type.

    Not "shrink until it fits": the size is grown from the floor until the *block*
    (lines x leading) would exceed the box, then stepped back. Growing rather than
    shrinking is what lets a four-character headline become 200px instead of being
    pinned to a declared 54.
    """
    family = _family(dna, role)
    ceiling = float(max_size or _step_size(dna, 0) * 1.15)
    best = float(min_size)
    size = float(min_size)
    while size <= ceiling:
        spacing = optical_leading(size)
        shape = measure_block(str(text).split('\n'), family, size, max(12.0, width),
                              bold=(ROLE_SPEC.get(role, {}).get('weight') == 'bold'),
                              tracking_px=optical_tracking(size), line_spacing=spacing)
        lines = len(shape.lines)
        fits = (shape.height <= height + 0.5
                and not shape.overflows_width
                and (not max_lines or lines <= max_lines))
        if not fits:
            break
        best = size
        size *= 1.04
    return round(best, 1)


# ------------------------------------------------------------- elements ------

def role_element(role: str, text: str, dna, x: float, y: float,
                 w: float, h: float, **over) -> dict:
    """One layer dict for a text element authored by role, not by number."""
    spec = dict(ROLE_SPEC.get(role) or ROLE_SPEC['body'])
    size = float(over.pop('size', None) or _step_size(dna, spec['step']))
    family_key = over.pop('family', None) or spec['family']
    family = dna.font(str(family_key))
    colour = over.pop('color', None) or spec['colour']
    layer = {
        'kind': 'text',
        'name': over.pop('name', '') or f'{role}-{str(text)[:8]}',
        'x': round(x, 2), 'y': round(y, 2),
        'w': round(max(w, 8), 2), 'h': round(max(h, 8), 2),
        'text': str(text),
        'font': family,
        'size': round(size, 1) if size != int(size) else int(size),
        'weight': over.pop('weight', None) or spec['weight'],
        'color': colour,
        'lineHeight': over.pop('lineHeight', None) or optical_leading(size,
                                                                    spec['leading']),
        'tracking': over.pop('tracking', None) if over.get('tracking') is not None
        else optical_tracking(size),
        'align': over.pop('align', 'left'),
        'anchor': over.pop('anchor', 'top'),
        'fit': over.pop('fit', 'grow'),
    }
    if spec['case'] == 'upper' and 'transform' not in over:
        layer['transform'] = 'uppercase'
    latin = _latin(dna, role)
    if latin and latin != family:
        layer['fontLatin'] = latin
    layer.setdefault('lineHeight', optical_leading(size))
    layer.update(over)
    return layer


def fit_numeral_size(number: str, unit: str, family: str, width: float,
                     requested: float, *, unit_scale: float = 0.30,
                     gap: float = 7.0, floor: float = 32.0) -> float:
    """The largest size at or below ``requested`` whose numeral *plus its unit* fits.

    **A monument numeral is one object, and its width is not its digit count.** p03 asked
    for a 268pt `280 ×` in a 546pt column; the three digits ink 518 and the 75pt `×` needs
    a further 97, so the unit hung into the next column and printed across that column's
    ruler — one blocker and two `rule-crosses-text` findings, all from a declared size
    that was never checked against the space it was given.

    This is the *declared size* question, which is different from the placement question
    `emit` asks. Placement cannot answer it: a `×` that does not fit beside its digits
    cannot be nudged into fitting, and the two things tried first — clipping it, and
    sliding the pair left — each traded one defect for another (a cropped unit; two
    numerals printed into the prose column beside them). The size has to be right before
    anything is placed, which is the rule R12 wrote down for the readability floor and
    which `display_fit` already follows.

    The scale is searched rather than solved: advance widths are per-glyph and the unit's
    size is a rounded product, so the width is only piecewise linear in the size.
    ``floor`` stops the search where a numeral stops being a monument — a column too
    narrow for that gets a reported overflow, not a 12pt numeral pretending to be one.
    """
    if not number or requested <= 0 or width <= 0:
        return requested

    def total(size: float) -> float:
        # **The unit is part of the numeral's width, and the numeral must fit.**
        # `numeral_element` emits the value with ``min(num_w + 6, ...)`` of width and
        # starts the unit at ``x + num_w + 7``; the pair therefore occupies
        # ``num_w + 7 + unit_w``, which is the number this function has to hold under
        # ``width``. Measuring ink alone reports "fits" for a pair whose box overhangs
        # by the padding, and p09's `88 %` came out 57 points past its column for
        # exactly that reason.
        ink = text_width(number, family, size, True) + 7.0
        if unit:
            unit_size = max(11.0, round(size * unit_scale, 1))
            ink += text_width(unit, family, unit_size, True) + 8.0
        return ink

    if total(requested) <= width:
        return requested
    best = float(max(int(floor), 1))
    if total(best) > width:
        return best
    for candidate in range(int(requested), int(best) - 1, -1):
        if total(float(candidate)) <= width:
            return float(candidate)
    return best


def numeral_element(text: str, dna, x: float, y: float, w: float,
                    size: float | None = None, *, colour: str = 'foreground',
                    unit_scale: float = 0.30, label: str = '',
                    caption: str = '', name: str = 'numeral') -> list[dict]:
    """A numeral with its unit set optically, optionally with a label and caption.

    The unit hangs at the numeral's cap height, aligned to the numeral's baseline —
    not on the numeral's line box, which sits well below the baseline.

    **The size is fitted to the measure before anything is measured with it**, exactly as
    the readability floor is settled before geometry is computed. A declared 268pt
    numeral in a 546pt column is not a page that needs a nudge; it is a size that was
    never legal, and every layer below this line inherits the answer.
    """
    number, unit = split_numeral(text)
    size = float(size or _step_size(dna, 1))
    family = _family(dna, 'data')
    size = fit_numeral_size(number, unit, family, float(w or 0.0), size,
                            unit_scale=unit_scale, floor=min(32.0, size))
    lh = line_height(family, size)
    out: list[dict] = []
    cursor = y
    if label:
        label_size = _step_size(dna, 11)
        out.append(role_element('label', label, dna, x, cursor, w,
                                line_height(family, label_size) + 2,
                                name=f'{name}-label', color=colour if colour != 'foreground' else 'muted'))
        cursor += line_height(family, label_size) + 10
    num_w = text_width(number, family, size, True)
    out.append({
        'kind': 'text', 'name': f'{name}-value',
        'x': round(x, 2), 'y': round(cursor, 2),
        'w': round(min(num_w + 6, max(w, num_w + 6)), 2), 'h': round(lh, 2),
        'text': number, 'font': family, 'size': size, 'weight': 'bold',
        'color': colour, 'lineHeight': 0.96, 'tracking': optical_tracking(size),
        'wrap': False, 'fit': 'exact', 'anchor': 'top',
    })
    if unit:
        unit_size = max(11.0, round(size * unit_scale, 1))
        unit_w = text_width(unit, family, unit_size, True) + 8
        # cap height sits ~0.72 em above the baseline; the numeral's box top is
        # ~0.88 em above it, so the offset is lh*(0.88-0.72)
        offset = lh * 0.17
        unit_x = x + num_w + 7
        # A numeral whose unit lands past the canvas is cut off by the projector, and
        # the unit is not decoration: `33` without its `%` is a different claim. p09's
        # `33 %` put the `%` at 1281.9px on a 1280px canvas — 1.9px over, invisible on
        # screen and cropped in export — because the value's advance grew when the
        # width model was corrected and nothing pulled the pair back in.
        #
        # So the pair is *pulled left* as a unit rather than clipped: the value and the
        # unit keep their gap, and the numeral starts a little further left. Only when
        # the pair is narrow enough to fit at all; a 2000px numeral has to be resized by
        # its author, and moving it cannot help.
        right = x + num_w + 7 + unit_w
        # A numeral whose unit lands past the canvas is cut off by the projector, and
        # the unit is not decoration: `33` without its `%` is a different claim. p09's
        # `33 %` put the `%` at 1281.9px on a 1280px canvas — 1.9px over, invisible on
        # screen and cropped in export — because the value's advance grew when the
        # width model was corrected and nothing pulled the pair back in.
        #
        # So the pair is moved left as a unit rather than clipped, and the column bound
        # is applied *before* the canvas bound so a numeral is pulled into the space it
        # was given rather than only into the page.
        #
        # **The order matters, and R13 learned it the hard way.** The column clamp alone
        # looked right on p03 — a 268pt `280` whose `×` overlapped the next column — and
        # moved p09's `88` and `33` left by 63 points, which put both numerals *inside*
        # the prose column beside them and turned two findings into four blockers. A
        # clamp that re-positions a display object into another object is not a repair.
        # So the column clamp is applied only when the shift is small enough to be a
        # nudge (a unit hanging past its column), and a numeral that genuinely does not
        # fit its column is left where its author put it and reported.
        frame = x + w
        if right > frame:
            shift = min(right - frame, x)
            if 0 < shift <= max(18.0, unit_size * 0.5):
                x = round(x - shift, 2)
                unit_x = round(unit_x - shift, 2)
                for layer in out:
                    layer['x'] = round(float(layer['x']) - shift, 2)
                right = x + num_w + 7 + unit_w
        if right > _CANVAS_W:
            shift = min(right - _CANVAS_W, x)
            if shift > 0:
                x = round(x - shift, 2)
                unit_x = round(unit_x - shift, 2)
                for layer in out:
                    layer['x'] = round(float(layer['x']) - shift, 2)
        out.append({
            'kind': 'text', 'name': f'{name}-unit',
            'x': round(unit_x, 2), 'y': round(cursor + offset, 2),
            'w': round(unit_w, 2), 'h': round(unit_size * 1.3, 2),
            'text': unit, 'font': family, 'size': unit_size, 'weight': 'bold',
            'color': colour, 'lineHeight': 1.0, 'tracking': 0,
            'wrap': False, 'fit': 'exact', 'allowEdge': True,
        })
    if caption:
        cap_size = _step_size(dna, 12)
        cap_h = measure_block([caption], _family(dna, 'caption'), cap_size,
                              max(20.0, w), False, optical_tracking(cap_size),
                              1.5).height
        out.append({
            'kind': 'text', 'name': f'{name}-caption',
            'x': round(x, 2), 'y': round(cursor + lh + 8, 2), 'w': round(w, 2),
            'h': round(cap_h + 4, 2), 'text': caption,
            'font': _family(dna, 'caption'), 'size': cap_size,
            'color': 'muted', 'lineHeight': 1.5,
            'tracking': optical_tracking(cap_size), 'fit': 'grow',
        })
    return out




def rotated_element(text: str, dna, x: float, y: float, w: float, h: float,
                    angle: float = -90, role: str = 'label', **over) -> dict:
    """A text layer drawn at an angle, with its *rotated* box recorded.

    Pack 2 is "display-字建筑": a rotated giant word, a split-colour word, a pull-quote.
    Rotation is the one of the three that changes what the page *occupies*: a 240×60
    label turned a quarter turn is a 60×240 object on the page, and every later pass that
    reasons about collisions (the audit's `text-collision`, `_clear_above`'s lift,
    `_settle_overset`'s nudge) must see the turned box or it will clear the wrong space.

    So the layer carries both: its authored `w`/`h` (what the emitter measured and what
    PowerPoint rotates about the box centre) and ``rotatedBox`` — the axis-aligned extent
    the rotation actually inks. `scene._norm_element` reads `rotatedBox` when present, so
    one measurement feeds every check. That is the same contract `voice.REGISTER_KEY`
    follows: the emitter states the settled answer rather than each later pass deriving
    its own.
    """
    layer = role_element(role, text, dna, x, y, w, h, **over)
    layer['rotation'] = float(angle)
    extent = rotated_extent(w, h, float(angle))
    layer['rotatedBox'] = [round(x - (extent[0] - w) / 2.0, 3),
                           round(y - (extent[1] - h) / 2.0, 3),
                           round(extent[0], 3), round(extent[1], 3)]
    return layer


def rotated_extent(w: float, h: float, angle: float) -> tuple[float, float]:
    """The axis-aligned extent a ``w × h`` box inks when turned by ``angle`` degrees.

    A rotation about the box centre, as PowerPoint applies it. At 0° and at 180° the box
    is unchanged; at a quarter turn the extents swap; at 30° the extent grows to the
    rectangle that contains the turned corners, which is why a rotated label needs more
    room than its own box says.
    """
    import math

    radians = math.radians(float(angle or 0.0))
    if abs(radians) < 1e-9:
        return (float(w), float(h))
    cos, sin = abs(math.cos(radians)), abs(math.sin(radians))
    return (float(w) * cos + float(h) * sin, float(w) * sin + float(h) * cos)










