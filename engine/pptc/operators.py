"""The pure operators a figure is assembled from.

Each one takes values and parameters and returns marks. None of them knows about a
page, a deck, a content node, an element name or an audit threshold. That is the
whole design constraint: a figure is *composed* from these, so a new kind of figure
is a new combination of the same operators, and never a new function that draws a
pre-named silhouette.

    repeat_along   place N marks on one lattice
    smooth_fill    turn N heights into N closed outlines
    scale_by       turn N values into N extents, and emit the scale they imply
    segment        cut one measure into contiguous spans, and diff two of them
    annotate       put labels beside marks without landing on type

Every operator has an invariant check (``check_*``) and every invariant has a code
so a caller can be told *which* claim broke. A checker never inspects a name: it
re-derives the relation from the numbers the operator was given.

**A warning about how this module reads to the wrong audience.** There used to be a
`OPERATORS.md` here — a prose contract, 11 kB, sitting inside the npm package where
any model that looked could find it. It described these operators as "an algebra,
not a chart menu", and it was true about the operators and misleading about the
product: the `ppt-deck` skill says nothing about `figure`, `proposal` or
`composition` (0 occurrences in 631 lines), because the deck this plugin wants is
hand-placed, not assembled by a strategy. A manual that advocates a path the skill
does not teach is a manual that sends an author down it. It has been removed; the
notes below are the whole contract now.

**There used to be a sixth, `polar_array`, and it was deleted on 2026-12-03.** It
partitioned a sweep into sectors — a pie, a gauge — and `check_sweep` guarded the
sum of the angles. Both were correct and neither could ever run: `figrender.render_figure`
accepts `RIDGE`/`BAR`/`SLOPE`/`STACK` and raises on anything else, so no form
consumes a `sector`, and nothing in the engine read `angular` or `radius` outside
the producer. It was an orphan, not a spare part: deleting it removed a branch that
could not be reached, not a capability.

`segment` is a different case and stays. Its *capability* is live — `figrender._render_stack`
does exactly what it describes ("each moment is a segment, each segment is its sum")
and implements the partition inline rather than calling this function. Two
implementations of one rule is a real defect and belongs on the list; an operator
whose output no renderer can accept is not.
"""

from __future__ import annotations

import math

__all__ = [
    'OperatorError', 'repeat_along', 'smooth_fill', 'scale_by',
    'segment', 'annotate', 'value_of',
    'check_pitch', 'check_apex', 'check_scale', 'check_segment',
    'check_labels',
]

EPS = 1e-6


class OperatorError(Exception):
    """An operator was given parameters it cannot honour, or broke its invariant."""

    def __init__(self, code: str, message: str, detail: dict | None = None):
        self.code = code
        self.detail = detail or {}
        super().__init__(f'{code}: {message}')


def _f(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------------ arrange --

def repeat_along(values, *, axis: str = 'x', origin=(0.0, 0.0), pitch: float,
                 cross: float, extents=None, slots=None) -> list[dict]:
    """Place one mark per value on a constant-pitch lattice.

    ``at`` is the distance along the axis. ``cross`` is the mark's own size *along*
    that axis (a slot's width, a row's height) and is the same for every mark — that
    uniformity is what makes the marks comparable. ``extent`` is the value-derived
    size in the *perpendicular* direction, taken from ``extents`` when a ``scale_by``
    result was supplied (zero otherwise — the operator is then only placing, and says
    so rather than inventing a length).

    ``origin`` is the measuring line: the baseline for a horizontal lattice (marks
    rise from it), the left edge for a vertical one (marks run right from it).

    A constant pitch is the entire claim this operator makes: equal spacing means
    equal footing, which is what makes a sequence read as a sequence and a ranked
    list read as a list. It does not know which of the two it is drawing, and it
    should not — one runs left to right and one runs top to bottom, and both are the
    same call with a different ``axis``.

    Overlap between neighbouring marks is *not* a violation. A ridge's shoulders are
    drawn over its neighbour's by construction; what would be a violation is a mark
    that left the lattice.

    Returns one dict per value::

        {id, slot, at, cross, extent, value, box: (x, y, w, h), axis}
    """
    if axis not in ('x', 'y'):
        raise OperatorError('op-axis', f'axis must be "x" or "y", got "{axis}"')
    origin_x, origin_y = _f(origin[0]), _f(origin[1])
    pitch = _f(pitch)
    if pitch <= 0:
        raise OperatorError('op-pitch-drift', f'pitch must be > 0, got {pitch}')
    count = len(values)
    if slots is not None and len(slots) != count:
        raise OperatorError('op-pitch-drift',
                            f'{len(slots)} slots for {count} values')
    marks: list[dict] = []
    for index, value in enumerate(values):
        at = float(slots[index]) if slots is not None else float(index)
        extent = _f(extents[index]) if extents is not None else 0.0
        along = at * pitch
        if axis == 'x':
            box = (origin_x + along, origin_y - max(extent, 0.0),
                   max(float(cross), 0.0), max(extent, 0.0))
        else:
            box = (origin_x, origin_y + along,
                   max(extent, 0.0), max(float(cross), 0.0))
        marks.append({
            'id': f'mark-{index + 1:02d}',
            'slot': index,
            'at': round(along, 6),
            'cross': round(float(cross), 6),
            'extent': round(extent, 6),
            'value': _f(value),
            'box': tuple(round(part, 6) for part in box),
            'axis': axis,
        })
    check_pitch(marks, pitch)
    return marks


def check_pitch(marks: list[dict], pitch: float) -> None:
    """Every mark sits exactly one pitch per slot from the origin, at one measure."""
    if not marks:
        return
    axis = marks[0]['axis']
    for mark in marks:
        expected = mark['slot'] * float(pitch)
        if abs(mark['at'] - expected) > 1e-6:
            raise OperatorError(
                'op-pitch-drift',
                f'mark {mark["id"]} sits at {mark["at"]:.4f} on {axis} but its slot '
                f'{mark["slot"]} requires {expected:.4f}')
    crosses = {round(mark['cross'], 4) for mark in marks}
    if len(crosses) > 1:
        raise OperatorError(
            'op-pitch-drift',
            f'marks are drawn at {len(crosses)} different measures {sorted(crosses)}; '
            'a lattice is one measure or it is not a lattice')
    slots = [mark['slot'] for mark in marks]
    if slots != sorted(slots):
        raise OperatorError('op-pitch-drift', f'slots are not in order: {slots}')


# -------------------------------------------------------------------- shape --

def smooth_fill(values, *, slots, half: float, baseline: float,
                lean=(-0.15, 0.11, -0.07, 0.17, -0.11, 0.07),
                shoulder=(0.44, 0.40), weld: bool = False,
                weld_sag: float = 0.72) -> list[dict]:
    """Turn one height per slot into one closed outline per slot.

    The *only* thing the outline is allowed to know is its own height: the summit
    is placed at ``baseline - height`` exactly, and the shoulder fractions are all
    measured as fractions of that same height. Smoothing therefore changes the
    silhouette and never the reading — which is the property that makes a ridge a
    drawing of a number instead of a picture of a mountain.

    Vertex count is ``len(shoulder) + 3``: a shape that gains vertices as it grows
    would be a drawing, and one that keeps them is an encoding.

    **``weld``: whether neighbouring outlines share their flanks.**

    With the default (``weld=False``) every outline starts and ends on the baseline, so
    two adjacent marks meet at the baseline only and the space between their flanks is a
    V-shaped hole. Measured on the engine's own fixture (`out/_diag/engine_only`,
    `p04-wage`): five flanks, a union box of 904×239 = 23.5% of the canvas, and **2.85%
    of ink** — the union is large and almost all of it is empty. That is the sentence
    「三角形外壳里大部分是空的」 written as arithmetic.

    With ``weld=True`` the flank a mark shares with its neighbour meets that neighbour
    at one common height instead of at the baseline, so there is no hole to fall
    through. The shared height is ``min(own, neighbour) * weld_sag``:

    * **``min``, not the mean.** A mean was tried first and it breaks the encoding: a
      120-high mark between two 150-high ones would meet its neighbours at 135, above
      its own summit, and the outline would top out above the value it stands for.
      ``check_apex` caught it as ``op-peak-off`` — 335 against an apex of 350. The
      smaller of the two is the only height that is a *floor* under both marks and
      therefore never above either.
    * **``weld_sag``, not 1.0.** A join at exactly the shorter peak turns every equal
      pair into a flat-topped block, which reads as a bar chart wearing a ridge's
      clothes. Dipping each join to 72% of the shorter peak keeps a visible saddle —
      the silhouette still reads as a ridge — while removing nine tenths of the hole.
      It is a declared constant, not a tuned one: 0.72 is the dip at which the joint is
      still deeper than the shoulder fraction (0.44), so the eye reads a valley between
      two summits rather than a step.

    The outer ends still close on the baseline: there is no neighbour there to weld to,
    and a ridge that began at a finite height would be claiming a value the data does
    not contain.
    """
    fractions = [float(value) for value in shoulder] or [0.44, 0.40]
    span = len(fractions)
    left_side = fractions[: (span + 1) // 2]
    right_side = fractions[(span + 1) // 2:]
    heights = [float(value) for value in values]
    # **The height two neighbours meet at.** `min` because only the smaller peak is a
    # floor under both — the mean was tried on real numbers and put a 120-high mark's
    # join at 135, above its own summit, which `check_apex` reported as `op-peak-off`.
    # `weld_sag` because a join at exactly the shorter peak turns every equal pair into a
    # flat-top and the drawing stops reading as a ridge.
    def join(index: int) -> float:
        """The shared height between mark ``index`` and ``index + 1``."""
        return min(heights[index], heights[index + 1]) * weld_sag

    shapes: list[dict] = []
    for index, value in enumerate(values):
        height = float(value)
        slot = float(slots[index]) if index < len(slots) else float(index)
        bias = float(lean[index % len(lean)]) if lean else 0.0
        cx = slot + half
        apex_x = cx + half * bias
        left_edge = join(index - 1) if (weld and index > 0) else 0.0
        right_edge = join(index) if (weld and index + 1 < len(heights)) else 0.0

        # **The flank is the legacy profile mapped onto ``[edge, height]``, and the
        # outline still closes on the baseline.**
        #
        # An unwelded flank runs from the baseline to the summit and stops at
        # ``height * fraction``. A welded flank runs from the shared edge to the same
        # summit, so the same fraction is read as a fraction of *that* run:
        # ``edge + (height - edge) * fraction``. Two properties follow by construction,
        # and they are the two that matter: the profile never rises above the summit
        # (``fraction ≤ 1`` and ``edge ≤ height``), and with ``edge = 0`` it is
        # bit-identical to the pre-`weld` numbers, so no historical page moves.
        def flank(edge: float, fraction: float) -> float:
            return baseline - (edge + (height - edge) * float(fraction))

        # **The first attempt welded the flanks and dropped the base, and the drawn area
        # went DOWN by half.** The outline ran from the shared edge to the summit and
        # closed at the far edge — so the region between the join height and the baseline
        # belonged to neither mark, and a ridge that used to have a V-shaped hole above
        # it acquired a much larger hole underneath. The measurement said so before the
        # page did: 64 103 pt² of ink became 31 376.
        #
        # `marksInk` is what the *reader* sees, and a reader sees a filled ridge: the
        # area under the curve is the drawing, not the outline's bottom edge. So a welded
        # mark carries its own column all the way down — up the left edge, along the
        # silhouette, down the right edge, and back along the baseline — which costs two
        # more vertices than an unwelded mark and is why the vertex count is
        # ``len(shoulder) + 5`` here rather than ``+ 3``. The invariant that matters is
        # unchanged: the count is a function of the *silhouette's* declaration, never of
        # the value, so the shape still encodes a number rather than drawing a picture.
        points: list[dict] = []
        if weld:
            # Two vertices at the same x: the baseline, then the shared edge. A
            # single point cannot be both, and the column between them is exactly the
            # area that the first welded version dropped.
            points.append({'x': round(cx - half, 3), 'y': round(baseline, 3)})
            points.append({'x': round(cx - half, 3),
                           'y': round(baseline - left_edge, 3)})
        else:
            points.append({'x': round(cx - half, 3), 'y': round(baseline, 3)})
        for step, fraction in enumerate(left_side):
            share = (step + 1) / (len(left_side) + 1)
            points.append({
                'x': round(cx - half + half * share, 3),
                'y': round(flank(left_edge, fraction), 3),
            })
        points.append({'x': round(apex_x, 3), 'y': round(baseline - height, 3)})
        for step, fraction in enumerate(right_side):
            share = (step + 1) / (len(right_side) + 1)
            points.append({
                'x': round(apex_x + (cx + half - apex_x) * share, 3),
                'y': round(flank(right_edge, fraction), 3),
            })
        if weld:
            points.append({'x': round(cx + half, 3),
                           'y': round(baseline - right_edge, 3)})
        points.append({'x': round(cx + half, 3), 'y': round(baseline, 3)})
        xs = [point['x'] for point in points]
        ys = [point['y'] for point in points]
        shapes.append({
            'id': f'shape-{index + 1:02d}',
            'slot': index,
            'value': height,
            'height': round(height, 6),
            'apex': {'x': round(apex_x, 3), 'y': round(baseline - height, 3)},
            'baseline': round(baseline, 3),
            'top': round(baseline - height, 3),
            'points': points,
            'box': (round(min(xs), 3), round(min(ys), 3),
                    round(max(xs) - min(xs), 3), round(max(ys) - min(ys), 3)),
            **({'weldEnds': [round(left_edge, 3), round(right_edge, 3)]} if weld else {}),
        })
    check_apex(shapes, baseline, welded=weld)
    return shapes


def check_apex(shapes: list[dict], baseline: float, *, welded: bool = False) -> None:
    """The drawn summit is exactly ``baseline - height``, not a smoothed fraction.

    ``welded`` relaxes exactly one clause and no more: a welded outline leaves the
    page baseline at its first vertex and rejoins it at its last, because those two
    vertices sit on the shared edge height instead. The summit, the outline's own top,
    and the vertex pairing are unchanged — the reading is still the height.
    """
    for shape in shapes:
        expected = float(baseline) - float(shape['height'])
        if abs(shape['apex']['y'] - expected) > 1e-3:
            raise OperatorError(
                'op-peak-off',
                f'{shape["id"]} peaks at y={shape["apex"]["y"]:.3f} but its value '
                f'{shape["height"]:g} requires {expected:.3f} '
                f'({shape["apex"]["y"] - expected:+.3f}pt off)')
        xs = [point['x'] for point in shape['points']]
        ys = [point['y'] for point in shape['points']]
        if abs(min(ys) - expected) > 1e-3:
            raise OperatorError(
                'op-peak-off',
                f'{shape["id"]} outline tops out at {min(ys):.3f}, not {expected:.3f}')
        if not welded:
            if abs(ys[0] - baseline) > 1e-3 or abs(ys[-1] - baseline) > 1e-3:
                raise OperatorError(
                    'op-peak-off', f'{shape["id"]} does not start and end on the baseline')
        elif ys[0] > baseline + 1e-3 or ys[-1] > baseline + 1e-3:
            # A welded outline is allowed to *finish above* the baseline (that is the
            # shared flank), never below it — below is the page's own axis, which the
            # bar renderer already learned not to cross.
            raise OperatorError(
                'op-peak-off',
                f'{shape["id"]} descends past the baseline '
                f'({ys[0]:.3f} / {ys[-1]:.3f} against {baseline:.3f})')
        if len(xs) != len(ys):
            raise OperatorError('op-peak-off', f'{shape["id"]} has an unpaired vertex')


# -------------------------------------------------------------------- scale --

def scale_by(values, *, domain, units: float, origin=(0.0, 0.0), axis: str = 'y',
             ticks: int = 4, unit: str = '', step=None) -> dict:
    """Map values onto one measure, and emit the scale that mapping implies.

    ``domain`` is ``{'min': 0, 'max': 'auto' | 'unit' | <number>}``:

    * a number is the declared ceiling;
    * ``'auto'`` is the largest value — the scale ends where the data ends;
    * ``'unit'`` is the unit's own ceiling, which for ``pp`` / ``%`` is 100. This is
      what lets a reader say "71.7 of 100" instead of "71.7 of 71.7", and it is why
      a percentage axis must not be auto-scaled: 71.7 next to 48.9 next to 18.8
      drawn against their own maximum is a picture of the ranking, not of the
      quantities.

    The tick lattice is the *same* linear map the marks use. A scale whose ticks
    were laid out by eye is decoration with numbers on it, and ``check_scale``
    refuses it.
    """
    numbers = [_f(value) for value in values]
    low = _f((domain or {}).get('min'), 0.0)
    raw_max = (domain or {}).get('max')
    if isinstance(raw_max, str):
        mode = raw_max.strip().lower()
        if mode == 'auto':
            high = max(numbers) if numbers else 1.0
        elif mode == 'unit':
            high = _unit_ceiling(unit, numbers)
        else:
            raise OperatorError('op-scale-nonlinear',
                                f'domain.max "{raw_max}" is not a number, "auto" or "unit"')
    else:
        high = _f(raw_max, max(numbers) if numbers else 1.0)
    if high - low <= 0:
        raise OperatorError('op-scale-nonlinear',
                            f'domain {low:g}..{high:g} has no span')
    units = _f(units)
    if units <= 0:
        raise OperatorError('op-scale-nonlinear', f'units must be > 0, got {units}')

    span = high - low
    extents = [units * (value - low) / span for value in numbers]
    ox, oy = _f(origin[0]), _f(origin[1])
    count = max(2, int(ticks or 4))
    lattice = []
    for step_index in range(count + 1):
        value = low + span * step_index / count
        lattice.append({
            'value': round(value, 6),
            'at': round(units * step_index / count, 6),
            'label': _tick_label(value),
        })
    # `step` names the *value* the lattice walks in, when the caller wants ticks that
    # are not simply the domain divided evenly. It does not replace the lattice: the
    # ticks are snapped onto whole multiples of `step` and a tick that falls outside
    # the domain is dropped. That is what lets a domain of −5..40 carry ticks at
    # −5 / 0 / 20 / 40 — the zero line has to be a named tick, because the page's
    # argument is that one group sits *below* it, and "below an unmarked line" is a
    # reading the reader has to supply. The lattice stays one linear map, which is the
    # only thing `check_scale` asserts.
    if step:
        stride = abs(_f(step))
        if stride > 0:
            first = math.ceil(low / stride - 1e-9) * stride
            snapped = []
            value = first
            while value <= high + 1e-9:
                snapped.append(value)
                value += stride
            # **A domain that starts below zero keeps its own floor as a tick.**
            #
            # Snapping to multiples of `step` alone drops −5 from a −5..40 lattice (the first
            # multiple of 20 at or above −5 is 0), and the axis then *silently becomes* a
            # 0..40 ruler whose title still says −5–40. p08's labour gap is the case: the
            # interval it declares is [−2, 2], which is only readable if the reader can see
            # that the axis runs below zero — and `_r9_selfcheck` asserts exactly that
            # ("轴含负值"), which is how the loss was caught after this function was rebuilt
            # from an older copy.
            #
            # So the domain's own minimum is prepended when it lies below the first snapped
            # value, and appended when the last snapped value falls short of the maximum.
            # The lattice stays one linear map; these are its two ends, named.
            if low < snapped[0] - 1e-9:
                snapped.insert(0, low)
            if high > snapped[-1] + 1e-9:
                snapped.append(high)
            if len(snapped) >= 2:
                lattice = [{
                    'value': round(value, 6),
                    'at': round(units * (value - low) / span, 6),
                    'label': _tick_label(value),
                } for value in snapped]
    scale = {
        'axis': axis,
        'origin': {'x': round(ox, 6), 'y': round(oy, 6)},
        'units': round(units, 6),
        'domain': {'min': round(low, 6), 'max': round(high, 6), 'mode': raw_max},
        'unit': str(unit or ''),
        'extents': [round(extent, 6) for extent in extents],
        'ticks': lattice,
        'baseline': {
            'x': round(ox, 3), 'y': round(oy, 3),
            'w': round(units, 3) if axis == 'x' else 1.0,
            'h': 1.0 if axis == 'x' else round(units, 3),
            'axis': axis,
        },
    }
    check_scale(scale)
    return scale


def _unit_ceiling(unit: str, numbers: list[float]) -> float:
    """The ceiling a unit implies, or the largest value when it implies none."""
    text = str(unit or '').strip()
    if text in ('%', 'pp', '‰'):
        return 100.0
    return max(numbers) if numbers else 1.0


def _tick_label(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f'{value:.1f}'


def value_of(scale: dict, extent: float) -> float:
    """Invert the scale: a drawn length back to the number it stands for."""
    domain = scale['domain']
    span = domain['max'] - domain['min']
    return domain['min'] + (float(extent) / float(scale['units'])) * span


def check_scale(scale: dict) -> None:
    """The ticks are the same linear map the marks are drawn with, and they carry numbers."""
    domain = scale['domain']
    span = domain['max'] - domain['min']
    units = scale['units']
    if len(scale['ticks']) < 2:
        raise OperatorError('op-scale-nonlinear',
                            f'a scale needs at least two ticks, got {len(scale["ticks"])}')
    for tick in scale['ticks']:
        expected = units * (tick['value'] - domain['min']) / span
        if abs(tick['at'] - expected) > 1e-3:
            raise OperatorError(
                'op-scale-nonlinear',
                f'tick {tick["value"]:g} sits at {tick["at"]:.4f} but the mark lattice '
                f'puts it at {expected:.4f}')
        if not str(tick.get('label') or '').strip():
            raise OperatorError('op-scale-nonlinear',
                                f'tick {tick["value"]:g} carries no number')
    for extent in scale['extents']:
        recovered = value_of(scale, extent)
        if math.isnan(recovered):
            raise OperatorError('op-scale-nonlinear', 'extent inverts to NaN')


# ------------------------------------------------------------------ segment --

def segment(values, *, domain, units: float, origin=(0.0, 0.0), axis: str = 'x',
            mode: str = 'absolute', pairs=()) -> dict:
    """Cut one measure into spans, and diff any two of them.

    ``mode='cumulative'`` stacks the values end to end (a partition: every point of
    the measure belongs to exactly one span). ``mode='absolute'`` lets each value
    start at the same origin, which is what a before/after pair on one axis is.

    A pair's span is ``|extent[a] - extent[b]|``, computed — never written down.
    That is why a bracket needs no number of its own: every value in it was already
    derived from the marks it joins, so the difference cannot drift away from the
    bars that carry it.
    """
    numbers = [_f(value) for value in values]
    low = _f((domain or {}).get('min'), 0.0)
    raw_max = (domain or {}).get('max')
    if isinstance(raw_max, str):
        mode_max = raw_max.strip().lower()
        high = (max(numbers) if numbers else 1.0) if mode_max == 'auto' else \
            _unit_ceiling('', numbers)
    else:
        high = _f(raw_max, max(numbers) if numbers else 1.0)
    span = high - low
    if span <= 0:
        raise OperatorError('op-segment-gap', f'domain {low:g}..{high:g} has no span')
    units = _f(units)
    ox, oy = _f(origin[0]), _f(origin[1])
    segments: list[dict] = []
    cursor = 0.0
    for index, value in enumerate(numbers):
        length = units * (value - low) / span
        start = cursor if mode == 'cumulative' else 0.0
        end = start + length
        if mode == 'cumulative':
            cursor = end
        segments.append({
            'id': f'segment-{index + 1:02d}',
            'slot': index,
            'value': round(value, 6),
            'from': round(low + (start / units) * span, 6),
            'to': round(low + (end / units) * span, 6),
            'start': round(start, 6),
            'end': round(end, 6),
            'extent': round(length, 6),
            'box': ((round(ox + start, 3), round(oy, 3), round(length, 3), 1.0)
                    if axis == 'x' else
                    (round(ox, 3), round(oy + start, 3), 1.0, round(length, 3))),
        })
    spans = []
    for pair in pairs or ():
        try:
            a, b = int(pair[0]), int(pair[1])
        except (TypeError, ValueError, IndexError):
            raise OperatorError('op-segment-gap', f'bad pair {pair!r}')
        if not (0 <= a < len(segments) and 0 <= b < len(segments)) or a == b:
            raise OperatorError('op-segment-gap',
                                f'pair ({a}, {b}) is not two distinct segments')
        lo = min(segments[a]['end'], segments[b]['end'])
        hi = max(segments[a]['end'], segments[b]['end'])
        spans.append({
            'pair': (a, b),
            'from': round(lo, 6),
            'to': round(hi, 6),
            'span': round(hi - lo, 6),
            'label': f'{abs(segments[a]["value"] - segments[b]["value"]):g}',
        })
    result = {
        'axis': axis,
        'origin': {'x': round(ox, 6), 'y': round(oy, 6)},
        'units': round(units, 6),
        'domain': {'min': round(low, 6), 'max': round(high, 6), 'mode': raw_max},
        'mode': mode,
        'segments': segments,
        'spans': spans,
        'total': round(sum(item['extent'] for item in segments), 6),
    }
    check_segment(result)
    return result


def check_segment(result: dict) -> None:
    """Nothing is lost in the partition, and every span equals the difference it claims."""
    segments = result['segments']
    if result.get('mode') == 'cumulative':
        for first, second in zip(segments, segments[1:]):
            if abs(first['end'] - second['start']) > 1e-4:
                raise OperatorError(
                    'op-segment-gap',
                    f'{first["id"]} ends at {first["end"]:.4f} but {second["id"]} '
                    f'starts at {second["start"]:.4f}')
    for span in result.get('spans') or []:
        a, b = span['pair']
        # In `absolute` mode both marks start at the same origin, so the span between
        # two of them is the difference of their extents. In `cumulative` mode a mark
        # *ends* where the next begins, so the gap between two bars is the extent of
        # the later one — the difference would be the distance between two ends, not
        # the hole between two segments. Two modes, two arithmetic meanings, and the
        # checker has to use the one the caller drew.
        if result.get('mode') == 'cumulative':
            expected = segments[max(a, b)]['extent']
        else:
            expected = abs(segments[a]['extent'] - segments[b]['extent'])
        if abs(span['span'] - expected) > 1e-4:
            raise OperatorError(
                'op-segment-gap',
                f'span {a}→{b} measures {span["span"]:.4f} but the two segments '
                f'imply {expected:.4f} in {result.get("mode")} mode')


# ----------------------------------------------------------------- annotate --

def annotate(marks, items, *, measure, avoid=(), clearance: float = 0.0,
             pad: float = 6.0) -> dict:
    """Place each label against its own measured box, never on top of anything.

    ``measure(text, size)`` is injected: this module holds no font table, which is
    what keeps it pure and what lets the caller use the same metric engine the
    build uses. ``clearance`` is the caller's one-glyph width, so a gap is never
    smaller than the type it separates.

    The order of preference is by mark, not by taste: inside the mark if the mark can
    hold the label, immediately after it if it cannot, and on the opposite side of
    the axis as a last resort. Every attempt is tested against ``avoid`` — the boxes
    the label must not land on — so a label that would sit on type is moved instead
    of explained away. A label that cannot be placed at all is reported with
    ``placed: False`` rather than silently dropped.
    """
    clearance = max(0.0, _f(clearance))
    pad = max(0.0, _f(pad))
    blocked = [_inflate(box, clearance) for box in avoid or ()]

    labels: list[dict] = []
    leaders: list[dict] = []
    for index, item in enumerate(items):
        mark = marks[int(item.get('mark', index))] if marks else None
        if mark is None:
            labels.append({'id': item.get('name') or f'label-{index + 1:02d}',
                           'text': str(item.get('text') or ''), 'box': (0, 0, 0, 0),
                           'placed': False, 'reason': 'no mark'})
            continue
        text = str(item.get('text') or '')
        size = _f(item.get('size'), 12.0)
        width, height = measure(text, size)
        width = max(_f(width), 1.0)
        height = max(_f(height), 1.0)
        mx, my, mw, mh = mark['box']
        preferred = str(item.get('place') or 'after')
        candidates = _candidates(preferred, mx, my, mw, mh, width, height,
                                 clearance, pad, mark['axis'])
        chosen = None
        for name, box in candidates:
            if not any(_intersects(box, other) for other in blocked):
                chosen = (name, box)
                break
        if chosen is None:
            name, box = candidates[0]
            labels.append({
                'id': item.get('name') or f'label-{index + 1:02d}',
                'text': text, 'box': tuple(round(part, 3) for part in box),
                'place': name, 'placed': False,
                'reason': 'every candidate lands on type it must avoid',
                'mark': mark['id'],
            })
            continue
        name, box = chosen
        leader = None
        if name in ('after', 'before', 'above', 'below'):
            leader = _leader(mark['box'], box, mark['axis'], name)
            leaders.append({'from': mark['id'], 'to': box, 'line': leader})
        record = {
            'id': item.get('name') or f'label-{index + 1:02d}',
            'text': text, 'box': tuple(round(part, 3) for part in box),
            'place': name, 'placed': True, 'mark': mark['id'],
            'fontSize': round(size, 2),
            'colour': item.get('colour'),
            'align': 'center' if name in ('above', 'below', 'inside', 'below-mark')
            else 'left',
            'weight': item.get('weight'),
            'tracking': item.get('tracking'),
        }
        if leader:
            # **The leader travels with the label, not only in the run-level list.**
            #
            # `leaders` was returned as its own array and every caller dropped it, so the
            # connection the operator had just computed — "this phrase belongs to that
            # mark" — existed for the length of one function call and then vanished. The
            # engine's `leaders` metric read a key no layer carried and reported 0 for a
            # deck in which the operator had placed dozens of them.
            #
            # `leaderBox` is the polyline's own bounding box: it is checkable against the
            # two boxes it joins, unlike a boolean "this is a leader", which any text box
            # could carry.
            xs = [point['x'] for point in leader]
            ys = [point['y'] for point in leader]
            record['leader'] = leader
            record['leaderBox'] = (round(min(xs), 3), round(min(ys), 3),
                                   round(max(xs) - min(xs), 3),
                                   round(max(ys) - min(ys), 3))
        labels.append(record)
    check_labels(labels, blocked)
    return {'labels': labels, 'leaders': leaders}


def _candidates(place, mx, my, mw, mh, w, h, clearance, pad, axis):
    """Ordered placements for one label: the requested one first, then fallbacks.

    Each candidate is a full box, so the caller can test it against the boxes it must
    avoid without knowing which placement produced it.
    """
    # "Inside" means the label fits in the mark *with clearance on both sides*.
    # Testing one side only lets a label sit exactly against the mark's left edge,
    # which reads as a label that escaped the bar even though it is technically
    # within it.
    inside = w + pad * 2 <= mw
    right = mx + mw
    bottom = my + mh
    anchors = {
        'after': (right + clearance, my + (mh - h) / 2),
        'before': (mx - clearance - w, my + (mh - h) / 2),
        'above': (mx + (mw - w) / 2, my - clearance - h),
        'below': (mx + (mw - w) / 2, bottom + clearance),
        # Inside a mark the label is right-aligned against its end, with `pad` of
        # clearance. A mark shorter than the label has no inside at all — placing it
        # there overflows the left end by however much it is too narrow, which on a
        # chart is a label printed outside the bar it labels.
        'inside': (right - pad - w, my + (mh - h) / 2),
    }
    order = [place, 'after', 'below', 'above', 'before']
    if inside:
        order.insert(1, 'inside')
    if axis == 'y':
        order = [place, 'after', 'before', 'above', 'below']
        if inside:
            order.insert(1, 'inside')
    seen, out = set(), []
    for name in order:
        if name in seen or name not in anchors:
            continue
        # `inside` is only a legal placement when the mark can hold the label with
        # clearance at both ends. Asked for explicitly on a mark that cannot, it has
        # to fall through to `after` — honouring the request would print the label
        # past the end of the bar it belongs to.
        if name == 'inside' and not inside:
            continue
        seen.add(name)
        ax, ay = anchors[name]
        out.append((name, (ax, ay, w, h)))
    return out


def _leader(mark_box, label_box, axis, place) -> list[dict]:
    """A two-point polyline from the mark's near edge to the label's near edge."""
    mx, my, mw, mh = mark_box
    lx, ly, lw, lh = label_box
    if place in ('above', 'below'):
        x = min(max(lx + lw / 2, mx + 2), mx + mw - 2)
        y0 = my if place == 'above' else my + mh
        y1 = ly + lh if place == 'above' else ly
        return [{'x': round(x, 3), 'y': round(y0, 3)},
                {'x': round(x, 3), 'y': round(y1, 3)}]
    y = ly + lh / 2
    x0 = mx + mw if place == 'after' else mx
    x1 = lx if place == 'after' else lx + lw
    return [{'x': round(x0, 3), 'y': round(y, 3)},
            {'x': round(x1, 3), 'y': round(y, 3)}]


def _inflate(box, amount: float) -> tuple[float, float, float, float]:
    x, y, w, h = box
    return (x - amount, y - amount, w + amount * 2, h + amount * 2)


def _intersects(a, b) -> bool:
    """Two boxes share more than 0.05pt of area on both axes.

    Tolerating a twentieth of a point is what keeps a label that is *flush* against
    a bar end from being reported as overlapping it: touching edges is the intended
    composition, and only actual intersection is a collision.
    """
    ax, ay, aw, ah = (float(part) for part in a[:4])
    bx, by, bw, bh = (float(part) for part in b[:4])
    return (min(ax + aw, bx + bw) - max(ax, bx) > 0.05
            and min(ay + ah, by + bh) - max(ay, by) > 0.05)


def check_labels(labels: list[dict], blocked) -> None:
    """No placed label lands on a box it was told to avoid."""
    for label in labels:
        if not label.get('placed'):
            continue
        for other in blocked:
            if _intersects(label['box'], other):
                raise OperatorError(
                    'op-label-collision',
                    f'label {label["id"]!r} lands on a box it must avoid '
                    f'(label {label["box"]}, blocked {other})',
                    {'label': label['id']})
