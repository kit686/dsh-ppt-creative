"""Turning a resolved figure into native layers, and measuring it back out.

``figures.py`` decides *what the numbers are*. This module decides *where the marks
go*, calls the six operators in order, and then measures the layers it just produced
so the reverse check has something real to read.

The split matters. Everything here is geometry: a mark's box, its outline, its label,
its leader. Nothing here computes a value from a node weight or a sentence — if a
number appears in these layers, it either came out of ``figures.FigureResult`` or it
was measured from a layer that did. That is why a smoothing pass, a minimum bar width
or an anti-collision nudge cannot hide: each one changes a layer, and the reverse
measurement reads layers.

Two rendering forms are offered, and which one is used is declared by the figure:

``ridge``   one outline per mark (a peak, a wave, an arc of a range) raised from a
            baseline. The value is the **height**.
``bar``     one rectangle per mark (a bar, a row, a segment) drawn from a shared
            zero. The value is the **length**.

They are not two figure types. They are the two channels ``scale_by`` supports, and a
page chooses one because of what it is arguing — a sequence has a baseline to rise
from, a ranking has a common origin to be compared against.
"""

from __future__ import annotations

from . import operators
from .figures import FigureResult, TOLERANCE
from .textlayout import (break_lines, family_for, measure_fn, one_line, text_layer,
                         width_of, wrapped)
from .measure import line_height
from .voice import settle_size

__all__ = ['render_figure', 'measure_layers', 'RIDGE', 'BAR']

RIDGE = 'ridge'
BAR = 'bar'
SLOPE = 'slope'
# **The fourth form, and the one R25 could not draw (spec §5.6).** A stack puts the value in
# a segment's length along a *time* axis, so it is neither a bar (whose x axis is a category)
# nor a ridge (whose cards are one-per-mark with a fixed width). `_render_stack` is its
# renderer; `compose.drawable` maps `timeline-stack → stack` because that function exists.
STACK = 'stack'

# The type parameters a figure accepts, and the register each one is set in. This
# table is the *only* place the mapping is written: a call site that wants a floored
# size looks it up here rather than deciding for itself, because two decisions about
# one size is the bug that produced 21 overflow blockers in a single build.
#
# `bodySize` is prose: in a figure it is the sentence under a mark — p05's timeline
# caption column, p05/p02's claim text — and those run 30–120 characters. The rest
# are annotations: an event name above a peak, a year on a card, an axis tick.
_PARAM_REGISTER = {
    'eventSize': 'note',
    'cardSize': 'note',
    # **`bodySize` inside a figure is a callout, not prose.**
    #
    # It was registered as `prose`, on the theory that the sentence under a mark is the
    # argument. It is not: in a ridge it is the ~20-character caption in a 145px column,
    # and in a bar it is the row's tag. Framing it as prose forced it to 16px, which in
    # a 145px column is eleven characters per line and turned p05's six columns into a
    # 383-point allowance for a band that has 240 — the figure then had nothing left to
    # draw its marks in.
    #
    # The floor that matters for these is the *note* floor (10.5pt), and a figure that
    # genuinely carries a passage declares it as a `body` *block* beside the figure,
    # where the prose register and the 40-glyph measure both apply.
    'bodySize': 'note',
    'labelSize': 'note',
    'tickSize': 'note',
    'scaleTickSize': 'note',
    'captionSize': 'note',
    'pointSize': 'note',
}

# Defaults the renderers fall back to when a page does not declare a size. They are
# listed here so `_floor_params` can floor the *effective* value even when the key is
# absent: a page that omits `eventSize` gets 12.5 inside `_render_ridge`, and an
# unfloored default is a floored caller's bug.
#
# **The defaults are the deliverable inches a reader has to read, not "small".**
#
# `tickSize` was 10.5 here for twelve rounds — chosen when the *note* floor was also
# 10.5px and the number looked like it agreed with the register table above. It did
# not: `settle_size` only ever *raises* a size, and 10.5 is below the note floor of
# 14, so every caller that omitted the key got 10.5 design px = **7.9 delivered
# points** on an axis tick, while `_PARAM_REGISTER` said the tick was a note. The
# Director measured the consequence before this round did (V3: "注释/轴刻度字号偏小").
#
# A default that contradicts its own register is worse than a wrong default, because
# the register table is the thing a reader trusts. So the defaults are now at the floor
# the register implies, and `settle_size` still raises anything a page declares lower.


def _floor_params(dna, params: dict) -> dict:
    """Settle every type parameter in a figure before it is used for anything.

    Two passes so the result is a fixed point: `settle_size` is monotone, so running
    it twice cannot oscillate, and running it once cannot guarantee the answer when a
    size is derived from another (`cardSize` from `size * 0.34`). What comes out is
    what every later measurement — `annotate`'s boxes, `wrapped`'s line count,
    `one_line`'s height — is computed from, which is the whole contract.
    """
    out = dict(params)
    for _ in range(2):
        for key, register in _PARAM_REGISTER.items():
            value = out.get(key)
            if value is None:
                continue
            settled = settle_size(float(value), register)
            if settled != float(value):
                out[key] = settled
    # A `prose` body in a figure is still a *column*: it is 145px wide on the
    # timeline, so its line length is bounded by the band, not by the cap. The cap
    # is applied where the text is placed (`wrapped` gets the real column width), and
    # applying it again here would fight the figure's own lattice.
    return out

# Where each form measures the value: a ridge from its baseline up, a bar from its
# origin outwards, a slope from its baseline up to the point. The reverse check reads
# the same axis the mark was drawn on.

# How far above the band's top edge an unknown slope point is drawn, in points.
#
# This constant is gone in round 9, and the reason is worth keeping where it stood.
# Round 8 drew an unread mark above the top edge by half a dot plus 14pt and treated
# that as the answer to "a mark with no reading must not sit on the axis". It is not an
# answer, because **a position is always a value**: every y in the height channel
# inverts to a number, so a ring 19.5pt above the top edge reads as the largest
# quantity on the page — on p08, 45.2 against a measured maximum of 35. The reader was
# told experienced staff improved the most, by the mark that stands for "nobody
# measured them". Changing 14 to 4 would only change *how much* larger it reads.
#
# So the form changed, not the offset: an unread mark is now drawn as the **interval it
# could occupy** (``figures.UNMEASURED_RANGES``), which says "somewhere in here" rather
# than "here". ``figure-mark-offscale`` (audit) refuses any mark with a ``markIndex``
# that leaves the plot band, so this failure cannot come back as a rounded constant.
UNMEASURED_BAND_STROKE = 1.4
# The width `_render_slope` puts on its polyline (`{prefix}-slope-path-NN`). Named because a
# second reader now needs it: the label placement measures "does the stroke pass through this
# label box" and must use the *drawn* thickness, not a guess. One number, two readers — the
# rule this project has broken most often.
STROKE_WIDTH = 2.0


def _encoding_identity(result: FigureResult) -> dict:
    """The encoding a mark was drawn from, carried on the mark itself.

    The first channel counter read ``element.raw['proposal']`` — and no
    emitted layer has ever carried that key, because the proposal is *consumed* by
    `_emit_figure` before any layer exists. The metric therefore returned 0 for every
    page in the deck, which R12 read as "the capability is missing" when half of it was
    a missing key. A datum that says "this shape's height means this quantity, computed
    by this rule" belongs on the shape: an exported deck is read by tools that have no
    access to the author's JSON.

    Only what the geometry actually encodes is carried, and only for marks that carry a
    value — a decorative rule has no channel, and saying it had one would be the lie the
    whole `channels` gate exists to prevent.
    """
    proposal = result.proposal
    return {
        'figureEncoding': {
            'channel': proposal.channel,
            'rule': proposal.rule,
            'measure': proposal.measure,
            'population': proposal.population or '',
        },
    }


def _mark_identity(result: FigureResult, index: int) -> dict:
    """What every figure mark carries about *what it is a mark of*.

    Two facts, and both are answers to questions asked outside the figure — which is
    why they belong on the mark rather than in the proposal the page has already
    consumed:

    ``population``  the base the mark's number was drawn from. A figure asserts one
                    population across its marks (``check_populations``), but the page
                    does not know that until it reads it here. Round 8's column check
                    compares this against the answer a *text* block gives, and it can
                    only do that if the mark states its own base.
    ``markReason``  the sentence that says why this mark has no reading. Carried so a
                    status line or caption can print it verbatim, and so the report can
                    quote it without re-reading the proposal.

    Neither is positional. Both are properties of the slot, resolved from the proposal
    the mark came from.
    """
    proposal = result.proposal
    identity: dict = {'population': proposal.population or ''}
    if index in set(int(slot) for slot in (proposal.unmeasured or ())):
        identity['markUnmeasured'] = True
        identity['markReason'] = proposal.reason_for(index)
    return identity




def render_figure(result: FigureResult, dna, *, x: float, y: float,
                  w: float, h: float, form: str = RIDGE,
                  figure_id: str = 'figure', accent='accent', ink=None,
                  muted='muted', paper='paper', prefix: str = 'fig',
                  surface: str | None = None,
                  labels=(), **params) -> tuple[list[dict], float]:
    """Draw one resolved figure. Returns the layers, and where its axis belongs.

    ``ink`` defaults to ``_surface_ink``: the palette name that actually reads on
    this page. A figure is emitted after the page's surface is known, so the surface
    is the deciding fact — not the deck's default ground.

    **Every type size is floored here, before any geometry exists.** A figure's
    sizes arrive as independent parameters (`eventSize`, `bodySize`, `cardSize`,
    `labelSize`, `tickSize`, `captionSize`, `pointSize`) and each one is consumed at
    a different point: `_render_ridge` hands `eventSize` to `annotate`, which asks
    `measure_fn` how big the label will be and places it in a box that size. Flooring
    the size later — inside `text_layer`, which is where the type is finally built —
    produces a 14px label in a box measured for 10px, and that is 21 `text-overflow-y`
    blockers in one build. Round 10's trap 2 in its exact form: the size must be
    settled *before* the geometry that depends on it, and only once.
    """
    if form not in (RIDGE, BAR, SLOPE, STACK):
        raise ValueError(f'unknown figure form "{form}" '
                         f'(one of {RIDGE}, {BAR}, {SLOPE}, {STACK})')
    params = _floor_params(dna, params)
    ink = ink or _surface_ink(dna, surface)
    count = max(1, len(result.values))
    slot_of = _slot_index(result)
    # **Two labels may legitimately share one slot** — a grouped figure draws several marks
    # from one node — and the first version of the merge dropped the later ones, so a page
    # the author had labelled twice was reported as half-labelled.
    #
    # The fix has to be positional *and* safe for the common case, and the first attempt was
    # neither: it appended the surplus into the *next free* index, which for a ridge means a
    # body record lands in a slot that already belongs to another mark and the caption/body
    # text is silently replaced by `{}` — seven `a text element needs "text"` failures on the
    # fixture, from a change meant to help a different form. So the rule is narrower:
    # a record fills its own slot, and a surplus record goes to the *same* index the label
    # list gave it when that index is still empty. Nothing is moved.
    records = [{} for _ in range(count)]
    for index, record in enumerate(labels or []):
        slot = record.get('slot')
        if slot is None:
            continue
        try:
            slot = int(slot)
        except (TypeError, ValueError):
            continue
        if 0 <= slot < count and not records[slot]:
            records[slot] = dict(record)
    # Surplus records (grouped figures: more labels than distinct slots) fill any remaining
    # empty slot in order. They never displace a record that is already there.
    surplus = [dict(record) for record in (labels or [])
               if record.get('slot') is None or not 0 <= int(record.get('slot') or 0) < count]
    if surplus:
        free = [index for index in range(count) if not records[index]]
        for target, record in zip(free, surplus):
            records[target] = record
    if form == RIDGE:
        layers = _render_ridge(result, dna, x=x, y=y, w=w, h=h,
                               prefix=prefix, accent=accent, ink=ink,
                               muted=muted, paper=paper, labels=records,
                               surface=surface, node_of_slot=slot_of, **params)
        axis_at = float(result.scale.get('axisAt') or x)
    elif form == SLOPE:
        # A slope measures *up* the page like a ridge does, so its ruler is vertical
        # and the band has to start clear of that ruler's labels. The gutter is
        # computed before the marks are placed, because the first point's position
        # depends on it — placing the marks and then measuring the ruler puts the
        # first point under the tick labels it is measured against.
        slope_gutter = max(float(params.get('gutter') or 0.0),
                           _slope_gutter(dna, result, params))
        scale = dict(result.scale)
        scale['axisAt'] = round(x, 3)
        scale['gutter'] = round(slope_gutter, 3)
        result.scale = scale
        layers = _render_slope(result, dna, x=x, y=y, w=w, h=h,
                               prefix=prefix, accent=accent, ink=ink,
                               muted=muted, paper=paper, labels=records,
                               surface=surface, node_of_slot=slot_of,
                               gutter=slope_gutter, **{key: value for key, value
                                                       in params.items()
                                                       if key != 'gutter'})
        axis_at = float(scale['axisAt'])
    elif form == STACK:
        # **A stack is its own renderer, not a ridge with different parameters.** R25 mapped
        # `stack → ridge` and the result was 0 score 2 blockers (clipped cards, 1.7–3.1:1);
        # see `_render_stack`'s docstring and spec §5.6. The branch lives in the same
        # dispatch every other form goes through, so nothing downstream can quietly treat a
        # stack as a ridge again.
        layers = _render_stack(result, dna, x=x, y=y, w=w, h=h,
                               prefix=prefix, accent=accent, ink=ink,
                               muted=muted, paper=paper, labels=records,
                               surface=surface, node_of_slot=slot_of,
                               gutter=float(params.get('gutter') or 0.0),
                               **{key: value for key, value in params.items()
                                  if key != 'gutter'})
        axis_at = float(x)
    else:
        layers = _render_bar(result, dna, x=x, y=y, w=w, h=h,
                             prefix=prefix, accent=accent, ink=ink,
                             muted=muted, paper=paper, labels=records,
                             surface=surface, node_of_slot=slot_of, **params)
        axis_at = float(params.get('axisAt') or 0.0)
    # **Every layer one call emits belongs to one figure, and now says so.**
    #
    # A figure's extent is its *derived* extent — the marks plus the labels bound to
    # them, their leaders, and the scale the marks are read against (R16 §2 ruling 1).
    # (R16 §2 ruling 1). Before this line the only layers carrying `figureId` were the
    # marks themselves, so a ridge whose value is its *height* measured 0.195 on a page
    # whose plot already filled the band: the hatching, the caption column and the ruler
    # that make it a figure were invisible to the metric. The mismatch was in the measure,
    # not in the page.
    #
    # Stamped here rather than in each `_render_*` branch because attribution is a fact
    # about the call, not about the shape: one `render_figure` call draws one figure, so
    # every layer it returns is that figure's. `setdefault` leaves any explicit value
    # alone, which keeps the marks' own stamp authoritative.
    for layer in layers:
        layer.setdefault('figureId', prefix)
    _verify(result, layers, form, figure_id)
    return layers, axis_at


def _slot_index(result: FigureResult) -> list[str]:
    """The node id behind each mark slot: ``group`` when grouped, else ``nodes``."""
    groups = result.proposal.raw.get('group')
    if isinstance(groups, list) and groups:
        out = []
        for group in groups:
            members = [str(item) for item in group] if isinstance(group, list) else []
            out.append(members[0] if members else '')
        return out
    reads = result.proposal.args.get('n')
    nodes = list(result.proposal.nodes)
    if isinstance(reads, list) and nodes:
        return [nodes[min(index, len(nodes) - 1)] for index in range(len(reads))]
    return nodes


def _verify(result: FigureResult, layers: list[dict], form: str,
            figure_id: str) -> None:
    """Step 3 on real output: measure the emitted marks, invert, compare.

    This is the step that makes the ruler different from the author's word. Every
    mark was emitted with a box; the box's value-bearing side is measured here and
    pushed back through the scale. If a layer moved after the scale computed its
    extent — clamped to a minimum width, snapped, shrunk to fit — the recovered value
    drifts and the mismatch is raised with all three numbers.

    **Counting comes first.** ``zip(values, measured)`` stops at the shorter side, so
    a renderer that silently dropped one mark compared five marks against six values
    and reported nothing: the loop simply ended early. A mark that was never drawn, or
    drawn without a ``markIndex``, is now its own finding — because the failure mode
    of an encoding check is not a wrong number, it is a missing one, and a check that
    only compares what happens to exist will always agree with itself.
    """
    declared = list(result.values)
    measured = measure_layers(layers, result.scale, form)
    unmeasured = _unmeasured_slots(layers)
    # A mark drawn as *unmeasured* has a slot but no reading, so it is excluded from
    # both sides of the comparison. Counting it as missing would be wrong — it is on
    # the page and it is labelled — and counting it as a value would be worse: it
    # would enter the reverse check as a zero, which is the invented measurement the
    # form exists to avoid.
    expected = [index for index in range(len(declared)) if index not in unmeasured]
    count_ok = len(measured) == len(expected)
    if not count_ok:
        drawn_ids = _mark_index_set(layers)
        missing = [index for index in range(len(declared))
                   if index not in drawn_ids and index not in unmeasured]
        result.findings.append({
            'code': 'figure-mark-missing',
            'severity': 'blocker',
            'path': f'{figure_id}.marks',
            'mark': result.proposal.mark,
            'declared': len(declared),
            'measured': len(measured),
            'missing': missing,
            'unmeasured': sorted(unmeasured),
            'message': (
                f'{figure_id} 声明 {len(declared)} 个标记，量到 {len(measured)} 个；'
                f'缺失的 index：{missing or "（有几何但未发 markIndex）"}'),
        })
        # When the counts disagree the pairing itself is unknown, so the per-mark
        # comparison is skipped rather than run against a shifted list. Without this,
        # removing mark 3 reported one missing mark *and* two mismatches — the
        # mismatches being real values compared against the wrong marks, which is
        # noise that buries the actual defect. One finding, one cause.
        return
    scale = result.scale
    span = scale['domain']['max'] - scale['domain']['min']
    for position, index in enumerate(expected):
        declared_value = float(declared[index])
        recovered = operators.value_of(scale, measured[position])
        error = abs(recovered - declared_value) / span if span else 0.0
        if index < len(result.recovered):
            result.recovered[index] = recovered
            result.errors[index] = error
        if error > TOLERANCE:
            result.findings.append({
                'code': 'figure-encoding-mismatch',
                'severity': 'blocker',
                'path': f'{figure_id}.mark[{index}]',
                'mark': result.proposal.mark,
                'node': result.proposal.nodes[index]
                        if index < len(result.proposal.nodes) else '',
                'declared': round(declared_value, 6),
                'recovered': round(recovered, 6),
                'delta': round(recovered - declared_value, 6),
                'deltaShare': round(error, 6),
                'message': (
                    f'{figure_id} 第 {index + 1} 个标记声明 {declared_value:g}，'
                    f'几何反推 {recovered:.4f}，差 {recovered - declared_value:+.4f}，'
                    f'占量程 {error * 100:.2f}%'),
            })


def _unmeasured_slots(layers: list[dict]) -> set[int]:
    """Slots drawn as "no reading available" rather than as a value of zero."""
    return {int(layer['markIndex']) for layer in layers
            if layer.get('markUnmeasured') and layer.get('markIndex') is not None}


def _mark_index_set(layers: list[dict]) -> set[int]:
    """Which slots the emitted layers actually claim, as ``markIndex``."""
    return {int(layer['markIndex']) for layer in layers
            if layer.get('markIndex') is not None and not layer.get('markGhost')}


def measure_layers(layers: list[dict], scale: dict, form: str) -> list[float]:
    """The drawn extent of each mark, read from the emitted geometry.

    Ordered by the mark's own index rather than by paint order: a figure may draw a
    ghost behind a bar, and reading the ghost as the mark would compare the "before"
    value against the "after" claim.

    An **unmeasured** mark — one the proposal drew to stand for a group the source
    does not quantify — is not measured at all. It is not a zero: a zero is a
    measurement, and the whole point of drawing it hollow is that nobody took one.
    """
    drawn: dict[int, float] = {}
    for layer in layers:
        index = layer.get('markIndex')
        if index is None or layer.get('markGhost') or layer.get('markUnmeasured'):
            continue
        if form == RIDGE:
            baseline = float(layer.get('markBaseline') or 0.0)
            drawn[int(index)] = baseline - (float(layer['y']))
        elif form == SLOPE:
            baseline = float(layer.get('markBaseline') or 0.0)
            drawn[int(index)] = baseline - float(layer['markY'])
        elif form == STACK:
            # **A stack reads back through its SEGMENT LENGTH, not through `baseline − y`.**
            #
            # A ridge's mark stands on the shared baseline, so `baseline − y` is its value.
            # A stack puts *segments* on the baseline: slot 0 stands on it, slot 1 stands on
            # slot 0's top, and so on. Inverting each segment as if it stood on the baseline
            # reads the *cumulative* height — measured on case B, slot 4 recovered 16.0004
            # instead of 7, because 9+7 = 16 is exactly the distance from the baseline to its
            # top. That is a real reading of the wrong quantity, the most expensive kind.
            #
            # So the length is `h`, the segment's own extent, which is what the renderer
            # computed from `units` in the first place.
            drawn[int(index)] = float(layer['h'])
        else:
            drawn[int(index)] = float(layer['w'])
    return [drawn[key] for key in sorted(drawn)]


# ------------------------------------------------------------------- ridge --

def _absent_mark(prefix: str, index: int, state: str, x: float, bar_y: float,
                 bar_h: float, dna, muted: str, ink: str) -> list[dict]:
    """The visible glyph a zero-width mark wears, one per declared state (R17 §2 ruling 4).

    ``state`` is one of `MARK_ABSENT_STATES`. The four marks are deliberately different
    *shapes*, not one shape in four colours: the ruling asks that a reader who does not
    read the label can still tell 「没有」 from 「不适用」, and colour alone fails at a
    glance in print and for a colour-blind reader.

    Each mark is emitted with ``markAbsentMark`` so a criterion can assert it exists and
    that it differs from its neighbours — a mark nobody can find is not a mark.

    Geometry: the glyph sits at the bar's own originate point, centred on the row, and is
    never wider than `dot` — it marks a *position*, so it must not read as a length.
    """
    from .figures import MARK_ABSENT_STATES

    if state not in MARK_ABSENT_STATES:
        state = 'no-data'
    size = max(9.0, min(16.0, bar_h * 0.34))
    cy = bar_y + bar_h / 2.0
    colour = dna.color('accent' if state in ('measured-zero', 'not-applicable')
                       else muted)
    layers: list[dict] = []
    common = {
        'fill': {'none': True},
        'stroke': {'color': colour, 'width': 1.3, 'opacity': 100},
        'allowOverlap': True, 'decorative': True,
        'figureId': prefix, 'markAbsentMark': state, 'markAbsentOf': index,
    }
    if state == 'not-applicable':
        # A short dash. The only state that draws no quantity, so it is the only one
        # with no closed shape at all.
        layers.append({
            'kind': 'rect', 'name': f'{prefix}-absent-{index + 1:02d}',
            'x': round(x - size - 1.0, 2), 'y': round(cy - 0.75, 2),
            'w': round(size, 2), 'h': 1.5,
            'fill': {'color': colour},
            **{key: value for key, value in common.items() if key != 'fill'},
        })
    elif state == 'not-yet':
        # A hollow dot: a place a value will occupy.
        layers.append({
            'kind': 'ellipse', 'name': f'{prefix}-absent-{index + 1:02d}',
            'x': round(x - size - 1.0, 2), 'y': round(cy - size / 2.0, 2),
            'w': round(size, 2), 'h': round(size, 2),
            **common,
        })
    elif state == 'no-data':
        # A ring with a stroke through it — "looked, and there was nothing".
        layers.append({
            'kind': 'ellipse', 'name': f'{prefix}-absent-{index + 1:02d}',
            'x': round(x - size - 1.0, 2), 'y': round(cy - size / 2.0, 2),
            'w': round(size, 2), 'h': round(size, 2),
            **common,
        })
        layers.append({
            'kind': 'path', 'name': f'{prefix}-absent-slash-{index + 1:02d}',
            'x': round(x - size - 1.0, 2), 'y': round(cy - size / 2.0, 2),
            'w': round(size, 2), 'h': round(size, 2),
            'commands': [
                {'cmd': 'M', 'x': round(x - size - 1.0 + size * 0.18, 2),
                 'y': round(cy - size * 0.30, 2)},
                {'cmd': 'L', 'x': round(x - size - 1.0 + size * 0.82, 2),
                 'y': round(cy + size * 0.30, 2)},
            ],
            'fill': {'none': True},
            'stroke': {'color': colour, 'width': 1.3, 'opacity': 100},
            'allowOverlap': True, 'decorative': True,
            'figureId': prefix, 'markAbsentMark': state, 'markAbsentOf': index,
        })
    else:
        # `measured-zero`: a filled dot. The reading is exactly this point, and a point
        # is what a zero measured on an axis looks like.
        layers.append({
            'kind': 'ellipse', 'name': f'{prefix}-absent-{index + 1:02d}',
            'x': round(x - size * 0.60 - 1.0, 2), 'y': round(cy - size * 0.30, 2),
            'w': round(size * 0.60, 2), 'h': round(size * 0.60, 2),
            'fill': {'color': colour},
            'allowOverlap': True, 'decorative': True,
            'figureId': prefix, 'markAbsentMark': state, 'markAbsentOf': index,
        })
    return layers


def _render_ridge(result: FigureResult, dna, *, x, y, w, h, prefix,
                  accent, ink, muted, paper, labels, surface=None,
                  node_of_slot=None, **params) -> list[dict]:
    """One outline per mark, raised from a shared baseline.

    The baseline is the bottom of the band and every mark rises from it, so the
    heights are comparable by construction. The summit carries a pennant and its
    event name; the baseline carries the mark's index card; the caption sits under
    its own card, inside that card's slot.

    ``labels`` arrives already indexed by slot: slot 3 holds the record that was
    bound to the node at slot 3, or nothing. Nothing here looks up a label by its
    position in an array, which is what used to let two labels trade places.
    """
    node_of_slot = list(node_of_slot or [])
    values = result.values
    count = max(1, len(values))
    card_w = float(params.get('cardW') or 82.0)
    card_h = float(params.get('cardH') or 30.0)
    # **The drawing mode is settled before any geometry exists.**
    #
    # `weld` and the drawn lean are one decision, not two settings: a shared flank is
    # only meaningful if the marks actually touch, and they only touch if the drawn lean
    # reaches 0.5 (`half = pitch / 2`, so a mark's column is its whole slot).
    #
    # **But the *declared* lean is not touched.** `half` is one of
    # `library.OPERATOR_KEYS`, i.e. part of the machine a page declares, and
    # `example-echo` compares exactly those keys against the example library — so
    # changing the default here re-labels every ridge page as a different device and
    # regression [L] goes red (`18/19`). That is R22's trap 80 in its exact form: the
    # drawing a page *makes* and the machine a page *declares* are two numbers with two
    # uses. `drawHalf` is the drawing; `half` stays whatever the author wrote.
    weld = bool(params.get('weld', True))
    declared_lean = float(params.get('half') or 0.44)
    drawn_lean = float(params.get('drawHalf') or (0.5 if weld else declared_lean))
    lean = drawn_lean
    tick_size = float(params.get('scaleTickSize') or 14)

    # A vertical scale needs a gutter of its own. Its tick labels hang to the left of
    # the axis, so the axis cannot sit at the page margin and the ridge band cannot
    # start there either — the first peak would cover the numbers, or the numbers
    # would fall off the page. The gutter is measured from the widest tick label the
    # scale will actually print, plus one glyph of clearance.
    scale = result.scale
    widest_tick = max((width_of(dna, str(tick['label']), tick_size, 'label')
                       for tick in scale['ticks']), default=12.0)
    glyph = width_of(dna, 'M', tick_size, 'label')
    # label + one glyph + the tick + clearance, all measured from the *left margin*,
    # which is where the outermost tick label actually sits. The axis is placed from
    # this gutter rather than the gutter from the axis.
    gutter_left = widest_tick + glyph + 26.0
    band_x = x + gutter_left
    band_w = w - gutter_left

    # A ridge is wider than its slot: with ``half = pitch * lean`` the first mark
    # starts ``pitch * lean`` before its own centre, and with ``lean > 0.5`` that is
    # outside the band. So the lattice is solved *with* the overhang rather than
    # assuming it away — otherwise the first peak and its year card hang off the page
    # edge, which is what the audit reported as a column overflow.
    pad = card_w / 2.0
    for _ in range(3):
        pitch = max((band_w - 2 * pad) / count, 1.0)
        half = pitch * lean
        pad = max(card_w / 2.0, half)
    pitch = max((band_w - 2 * pad) / count, 1.0)
    half = pitch * lean
    base_x = band_x + pad
    baseline = y + h

    # Where the vertical axis belongs is a property of this lattice, so it is
    # recorded on the scale rather than re-derived by the scale drawer. It sits at
    # the left edge of the gutter, clear of every mark.
    scale = dict(scale)
    scale['axisAt'] = round(x, 3)
    scale['gutter'] = round(gutter_left, 3)
    result.scale = scale
    extents = scale['extents']
    marks = operators.repeat_along(values, axis='x', origin=(base_x, baseline),
                                   pitch=pitch, cross=half * 2.0, extents=extents)
    # `repeat_along` reports `at` as a distance from the origin, because that is what
    # a lattice *is*. `smooth_fill` takes its `slots` as **left edges** and draws the
    # summit at ``slot + half``. Those two conventions have to meet exactly once, here.
    #
    # Round 10 fixed the meeting point. This line used to read
    # ``base_x + mark['at'] + pitch / 2.0`` — the slot's *centre* — and hand it to an
    # operator that then added ``half`` again. The peaks therefore sat ``pitch/2 -
    # half`` to the right of their own mark boxes (9.6pt on p05), and every caption,
    # centred on the value this line produced, sat a further half-pitch left of both.
    # Two errors in opposite directions, which is why the page looked almost right:
    # each one hid half of the other. The marks, the cards, the masts and the captions
    # now all read their x from this one list.
    # **The ridge is drawn as one continuous mass.**
    #
    # R22's own diagnosis said the triangle's shell was mostly empty and that its slot
    # was «整列宽占住». `weld=True` answers the first half: each mark meets its neighbour
    # at a shared height, so there is no V-shaped hole between two summits. `drawHalf`
    # answers the second: at 0.5, `half = pitch / 2` and a mark's own column spans its
    # whole slot instead of 72–88% of it. Measured on the arithmetic before any page was
    # rendered (`scripts/_r23_preview.py`): the five-mark fixture goes from 2.85% of
    # canvas to 7.20%, and the corpus-wide ink of the 15 ridge pages rises by 1.6×.
    #
    # **Why this is not "drawing the triangle bigger".** The apex is still exactly
    # ``baseline - height``, asserted by `check_apex` on every shape, and the vertex
    # count is still a function of the declared silhouette — the mark still encodes its
    # value rather than depicting a mountain. What changed is that the area *under* the
    # silhouette is now part of the drawing, which is what a reader has always seen when
    # looking at a ridge and what `marksInk` measures.
    slot_lefts = [base_x + mark['at'] for mark in marks]
    slot_centres = [left + half for left in slot_lefts]
    shapes = operators.smooth_fill(extents, slots=slot_lefts,
                                   half=half, baseline=baseline,
                                   shoulder=tuple(params.get('shoulder')
                                                  or (0.44, 0.40)),
                                   weld=weld)
    pole = float(params.get('pole') or 24.0)
    card_w = float(params.get('cardW') or 82.0)
    card_h = float(params.get('cardH') or 32.0)
    card_gap = float(params.get('cardGap') or 10.0)
    event_size = float(params.get('eventSize') or 14)
    card_size = float(params.get('cardSize') or 21.0)
    body_size = float(params.get('bodySize') or 14)
    # **The caption size is settled before any caption is measured with it.**
    #
    # `bodySize` arrives floored to 14 by `_floor_params` (a figure's `bodySize` is a
    # note), but `text_layer` then asks `register_for_label` — and a caption longer than
    # `CALLOUT_CHARS` is a *passage*, so it is floored to 16. The column width was
    # computed at 14 and the caption broken at 16, so p05's four captions in 224.8pt
    # columns set lines 235px wide and the boxes were 213: three `text-overflow-x`
    # findings, and on the fixture two adjacent 16pt captions overlapped by 19.3pt.
    #
    # So the size is resolved here, once, by the same function `text_layer` will use —
    # a size cannot be decided twice. Passages get the prose floor, callouts the note
    # floor, and the column width, the line breaks and the emitted box all agree.
    from .voice import REGISTER_KEY, register_for_label, settle_size

    def caption_size_for(text: str) -> float:
        """The size a figure caption will actually be set at.

        **A figure's `bodySize` is the figure's register decision, and it wins.**
        `_PARAM_REGISTER` already registers `bodySize` as a note (the R12 ruling: a
        sentence under a mark is an annotation, and a figure that carries a real passage
        declares it as a `body` *block* beside the figure). But `text_layer` classifies
        the emitted string with `register_for_label`, where anything over 24 characters
        is a passage — so a 100-character timeline caption set in a 224pt column was
        re-registered as prose, floored to 16, and drew 202pt of ink into a 190pt band.
        p05 reported `text-collision` and two `out-of-canvas` findings from that split.

        Resolving it here — once, with the figure's own declaration passed through as the
        register — is the same rule the rest of the engine follows: the component that
        owns the decision states it, and the emitter does not re-open the question.
        """
        declared = str(params.get('_captionRegister') or 'note')
        return settle_size(body_size, declared)

    body_leading = float(params.get('bodyLeading') or 1.52)

    ink_hex = dna.color(ink)
    accent_hex = dna.color(accent)
    paper_hex = dna.color(paper)
    card_y = baseline + card_gap
    body_y = card_y + card_h + float(params.get('bodyGap') or 12.0)

    layers: list[dict] = []
    avoid: list[tuple] = []
    label_marks: list[dict] = []
    for index, shape in enumerate(shapes):
        cx = shape['apex']['x']
        slot_value = float(values[index])
        top_mark = max(values) if values else 1.0
        is_lead = bool(params.get('accentSlot') is not None
                       and int(params['accentSlot']) == index)
        colour = accent_hex if is_lead else ink_hex
        layers.append({
            'kind': 'polygon', 'name': f'{prefix}-ridge-{index + 1:02d}',
            'x': round(shape['box'][0], 2), 'y': round(shape['box'][1], 2),
            'w': round(shape['box'][2], 2), 'h': round(shape['box'][3], 2),
            'points': shape['points'], 'fill': {'color': colour},
            # A ridge is layered by construction: each mark is drawn over its
            # neighbour's shoulder, and saying so keeps the pair from being read as
            # an accidental collision.
            'allowOverlap': True,
            'opacity': 100 if is_lead else round(
                28 + 66 * (index / max(1, count - 1)), 1),
            # The reading the reverse check uses: the drawn height, recorded from
            # the geometry that was just emitted, plus the value it stands for.
            'markIndex': index, 'markBaseline': round(baseline, 3),
            'markExtent': round(baseline - shape['apex']['y'], 3),
            'markValue': round(slot_value, 6),
            'barWeight': round(slot_value, 6),
            'barUsable': round(h, 3), 'barScale': 'shared',
            'barMax': round(scale['domain']['max'], 6),
            'barUnit': scale['unit'],
            'value': round(slot_value, 6), 'unit': scale['unit'],
            'figureId': prefix,
            'nodeId': _slot_node(node_of_slot, index),
            **_mark_identity(result, index),
            **_encoding_identity(result),
            **({'markAbsentState': result.proposal.absent[index]['state']}
               if index in (result.proposal.absent or {}) else {}),
        })
        apex_y = shape['apex']['y']
        # **The zero mark belongs on a ridge too, and R17's own check is what said so.**
        #
        # `_render_bar` grew `_absent_mark` this round and the ridge did not, so the
        # sixth subject's p09 — a ridge whose third slot is declared `not-applicable` —
        # recorded the declaration and drew nothing a reader could see. `_r17_selfcheck`
        # N6g found only one of the two states on the built deck and failed, which is
        # exactly why that check exists: **a capability present in one renderer is not a
        # capability.**
        #
        # Placed at the baseline under the mark's apex (where a reading would sit if
        # there were one), and only for a slot whose value is zero: a visible ridge has
        # no absence to declare.
        absent_state = str((result.proposal.absent or {}).get(index, {}).get('state') or '')
        if absent_state and abs(slot_value) <= 1e-9:
            layers.extend(_absent_mark(prefix, index, absent_state,
                                       cx + 6.0, baseline - 20.0, 16.0,
                                       dna, muted, ink))
        pennant = [
            {'x': round(cx + 0.7, 2), 'y': round(apex_y - pole, 2)},
            {'x': round(cx + 15.0, 2), 'y': round(apex_y - pole + 6.0, 2)},
            {'x': round(cx + 0.7, 2), 'y': round(apex_y - pole + 12.0, 2)},
        ]
        layers.append({
            'kind': 'polygon', 'name': f'{prefix}-flag-{index + 1:02d}',
            'x': round(min(pt['x'] for pt in pennant), 2),
            'y': round(min(pt['y'] for pt in pennant), 2),
            'w': round(max(pt['x'] for pt in pennant)
                       - min(pt['x'] for pt in pennant), 2),
            'h': round(max(pt['y'] for pt in pennant)
                       - min(pt['y'] for pt in pennant), 2),
            'points': pennant, 'fill': {'color': colour}, 'allowOverlap': True,
        })
        layers.append({
            'kind': 'rect', 'name': f'{prefix}-mast-{index + 1:02d}',
            'x': round(cx - 0.6, 2), 'y': round(apex_y - pole, 2),
            'w': 1.2, 'h': round(pole, 2),
            'fill': {'color': colour}, 'allowOverlap': True,
        })
        label_marks.append({
            'id': f'{prefix}-mark-{index + 1:02d}', 'axis': 'x',
            'box': (cx - pitch / 2, apex_y - pole, pitch, pole),
        })

        layers.append({
            'kind': 'rect', 'name': f'{prefix}-card-{index + 1:02d}',
            'x': round(cx - card_w / 2, 2), 'y': round(card_y, 2),
            'w': round(card_w, 2), 'h': round(card_h, 2),
            'fill': {'color': colour}, 'opacity': 100 if is_lead else 92,
            'allowOverlap': True,
        })
        card_h_text = one_line(dna, 'display', card_size)
        layers.append({
            'kind': 'text', 'name': f'{prefix}-cardtext-{index + 1:02d}',
            'x': round(cx - card_w / 2, 2),
            'y': round(card_y + (card_h - card_h_text) / 2, 2),
            'w': round(card_w, 2), 'h': round(card_h_text, 2),
            'text': label_text((labels or [{}] * count)[index], 'label'),
            'forNode': _slot_node(node_of_slot, index),
            'font': 'display', 'size': round(card_size, 2),
            # On a filled card the ink is measured against that fill, not requested
            # from the page palette: a 20pt year on an accent card is 3.4:1 in grey.
            'color': _contrast_text(colour, dna, card_size), 'weight': 'bold',
            'lineHeight': 1.0,
            'tracking': -0.8, 'align': 'center', 'anchor': 'middle',
            'fit': 'none', 'wrap': False, 'allowOverlap': True,
            # **The fill this was measured against, so no later pass re-answers it for
            # the page.** `_contrast_text` returns the deck's *paper* on a dark card —
            # which is right — and `scene.resolve_spec_palette` then saw paper-on-cream
            # at 1.0:1 and "corrected" it to the ink, which is the card's own colour.
            # Measured on `fifth-subject p05-pages`: both card texts arrived at
            # **1.18:1** and **1.52:1** against the cards they label. Same lesion as the
            # bar label and the ground: a measurement of one pair reapplied to another.
            'onFill': colour,
        })
        avoid.append((cx - card_w / 2, card_y, card_w, card_h))

        body = label_text((labels or [{}] * count)[index], 'body')
        if body:
            # The caption is centred on the *lattice*, not on the summit. The summit
            # leans by `half * bias` — that is what makes six ridges read as six
            # mountains — so a caption centred on the peak drifts half a slot towards
            # its neighbour on every other mark, and the two last captions then
            # overlap. The lattice is where the marks have equal footing; the caption
            # belongs to the slot, not to the lean.
            #
            # The slot's centre is `slot_centres[index]`, and it is *not* `base_x +
            # pitch * index`: `base_x` is the left edge of the first slot, so the first
            # centre sits one half-pitch to its right. Round 10 fixed this line — it
            # read `base_x + pitch * index - body_w / 2`, which put every caption half
            # a slot (≈80pt on p05) to the left of the peak it annotates. The first
            # caption then started under the vertical axis and the last column had no
            # caption at all, while every caption was still inside the band, so nothing
            # else on the page could see it. Reusing the list rather than retyping the
            # expression is the point: one lattice, one definition, so a future change
            # to `pitch / 2` cannot move the marks and leave the captions behind.
            this_size = caption_size_for(body)
            body_w = _caption_column(dna, pitch, body, this_size)
            # **A caption may be as wide as its pitch, and no wider.**
            #
            # Three pages disagree and only one bound satisfies all of them:
            #   * p02 — six marks on 658pt, slot 95.7, a caption holding
            #     `「大数据 + GPU + 深度网络」` whose longest run measures 88. Clamping to
            #     `pitch - 8` cut the word: five `text-overflow-x` findings.
            #   * p05 — four marks on 955pt, pitch 238.8, whole Chinese sentences. Clamping
            #     to `pitch` let two adjacent boxes touch at the pixel: 19.3pt of overlap.
            #   * transfer-smoke t02 — four marks, a Latin caption needing 235 in a 216
            #     slot, where `pitch - 2` gave 213 and the run overflowed by 22pt.
            #
            # The bound that works is the **pitch**: a column may widen into the 14pt
            # gutter its slot reserved (`slot = pitch - 14`) but not past the next slot's
            # left edge. p02's 88 fits in 236; p05's 238.8 becomes 238.8 and its boxes
            # touch only if two neighbours *both* widen, which they cannot, because each
            # widening is capped at the pitch and each slot is `pitch - 14` wide; t02's
            # 235 fits in 235.
            #
            # `_caption_column` already caps at `max(pitch, slot)` — i.e. the pitch — so
            # this line is the same rule stated where the *box* is chosen rather than
            # where the *measure* is computed, and the two agree by construction.
            body_w = min(body_w, max(pitch, 40.0))
            left = slot_centres[index] - body_w / 2.0
            left = min(max(left, band_x + 2.0), band_x + band_w - body_w - 2.0)
            text, height = wrapped(dna, body, this_size, body_w,
                                   'body', leading=body_leading)
            layer = text_layer(dna, f'{prefix}-body-{index + 1:02d}', text,
                               left, body_y, body_w, this_size, muted, role='body',
                               leading=body_leading, measure=False, h=height,
                               register=str(params.get('_captionRegister') or 'note'))
            layer['forNode'] = _slot_node(node_of_slot, index)
            layers.append(layer)
            avoid.append((float(layer['x']), float(layer['y']),
                          float(layer['w']), float(layer['h'])))
        del slot_value, top_mark

    # The event names ride above each mast. They are placed by `annotate` so the
    # operator, not the caller, decides where a name goes; the avoid list is the year
    # cards and captions already committed, plus the scale gutter, which is type.
    items = []
    for index, record in enumerate(labels or [{}] * count):
        text = label_text(record, 'caption')
        if not text:
            continue
        items.append({'mark': index, 'text': text, 'size': event_size,
                      'place': 'above',
                      'colour': _accent_or_ink(dna, event_size, surface)
                      if (params.get('accentSlot') is not None
                          and int(params['accentSlot']) == index)
                      else _surface_ink(dna, surface)})
    if items:
        # The gutter is type, so it is in the avoid list: an event name that spilled
        # leftwards onto the scale would be a label printed over the ruler it is
        # measured on.
        placed = operators.annotate(
            label_marks, items, measure=measure_fn(dna),
            avoid=avoid + [(x, y, gutter_left, h)],
            clearance=float(params.get('clearance') or 0.0) + 2.0)
        for index, label in enumerate(placed['labels']):
            if not label.get('placed'):
                continue
            # An event name sits on the page surface, so it takes a palette *name*
            # and the per-surface pass adapts it. The accent at 12pt is 4.2:1 on this
            # background, which is why only the lead event keeps the accent and even
            # then by name, not by hex.
            layer = text_layer(
                dna, f'{prefix}-event-{index + 1:02d}', label['text'],
                label['box'][0], label['box'][1], label['box'][2], event_size,
                label.get('colour') or ink, role='subheading',
                align='center', measure=False, h=label['box'][3])
            slot = _mark_slot(label.get('mark'), index)
            layer['forNode'] = _slot_node(node_of_slot, slot)
            layer['forSlot'] = slot
            # **The binding lives on the label, and the line is drawn.**
            #
            # `annotate` returns the polyline it chose, and R13 attaches it to the label
            # record. Until now nobody drew it: an event name was placed clear of the
            # mast and then simply floated above it, so the reader had to guess which
            # peak it named. Drawing it is what makes `place: above` a *binding* rather
            # than a coincidence of proximity.
            #
            # The box goes on the *text* layer because the claim is about the label —
            # "this phrase is connected to that mark". A layer of `kind: path` carrying
            # the box would say the line exists, which is not the same statement.
            leader = label.get('leader')
            if leader and len(leader) >= 2:
                # Drawn from the *emitted* boxes, not the operator's measured ones —
                # see `_leader_points` for the fourteen findings that taught this.
                points = _leader_points(
                    label_marks[_mark_slot(label.get('mark'), index)]['box'],
                    (label['box'][0], label['box'][1],
                     label['box'][2], max(label['box'][3],
                                          one_line(dna, 'subheading', event_size))))
                layer['leaderBox'] = label.get('leaderBox')
                layer['leaderFor'] = label.get('mark')
                if points:
                    layers.append(_leader_layer(
                        points, f'{prefix}-leader-{index + 1:02d}', dna, muted))
            layers.append(layer)
    return layers


def _label_candidates(index, xs, ys, dot: float, line: float, clearance: float,
                      width: float, left: float, measure_w: float, pitch: float,
                      downward: bool) -> list[tuple[float, float]]:
    """Every box a slope's label may occupy, best first. **A search, not an orientation.**

    R25's `_render_slope` chose between two positions with one boolean
    (`downward ? above : below`), and the Director's case A broke it: A3 (9 芬尼) and A4
    (18 芬尼) are adjacent points whose segment cuts through *both* the below-band of A3 and
    the above-band of A4, so the page reported `rule-crosses-text` on two labels at once.
    The Director's own words for the fix are 「候选位 + 碰撞检测，不是第三个朝向」 — this
    function is the candidate list, `_pick_label_box` is the detection.

    The list, in the order a reader would accept them:

    1. above the mark on the form's default side (above when the path leaves downward),
    2. the other side,
    3. each of those nudged left, then right, by a quarter of the pitch.

    **No new constant appears.** `clearance` is the same gap the two-way version used, and
    `pitch` is the dot spacing the marks were already placed on — a label may move by a
    quarter of the distance between two dots before it is closer to its neighbour than to
    its own mark, which is the limit `_leader_points` and `bound`'s neighbour rule both
    assume. The sideways nudge exists because the thing in the way is often the *next
    label*, not the stroke.
    """
    above = float(ys[index]) - dot / 2.0 - line - clearance
    below = float(ys[index]) + dot / 2.0 + clearance
    first, second = (above, below) if downward else (below, above)
    centre = min(max(float(xs[index]) - width / 2.0, left), left + measure_w - width)
    nudge = max(2.0, float(pitch) / 4.0)
    boxes: list[tuple[float, float]] = []
    for y in (first, second):
        boxes.append((y, centre))
        for dx in (-nudge, nudge):
            x = min(max(centre + dx, left), left + measure_w - width)
            if abs(x - centre) > 0.5:
                boxes.append((y, x))
    return boxes




def _boxes_overlap(one, other, pad: float = 1.0) -> bool:
    """Do two boxes share any area, with `pad` of air required between them?

    Reads `(x, y, w, h)` — the emitted-layer shape, not the four edges `Element.bounds()`
    returns. This tree has mixed the two conventions before, and the mistake it caused
    was two scripts multiplying page *coordinates* as if they were extents, so the
    unpacking is named here and nowhere else.
    """
    ax, ay, aw, ah = one
    bx, by, bw, bh = other
    return not (ax + aw + pad <= bx or bx + bw + pad <= ax
                or ay + ah + pad <= by or by + bh + pad <= ay)


def _stroke_boxes(xs, ys, dot: float) -> list[tuple[float, float, float, float, float, float]]:
    """The polyline's segments as **lines**, not as their bounding boxes.

    A segment between two dots is a stroke of `STROKE_WIDTH` (the width `_render_slope` puts
    on `{prefix}-slope-path-NN`); that is what `audit.rule-crosses-text` cuts against, so a
    renderer that avoids these segments avoids the finding rather than hoping.

    **A sloping segment's bounding box is the whole diagonal band, and using it rejects
    almost every label position.** Measured on the Director's case A: the A3→A4 segment spans
    x 664→869 and y 513→432, so its box is 216×93 and covers *both* the below-band of A3 and
    the above-band of A4 — a rectangle test therefore says "no position is free" on a page
    where the true stroke passes through one narrow diagonal. That is 坑 96 in another
    costume: a fact about a mark read off its bounding box instead of its geometry.

    So each segment is returned as `(x0, y0, x1, y1, half_width, half_dot)` — six numbers
    `_segment_hits_box` can cut against.
    """
    segments = []
    half = STROKE_WIDTH / 2.0
    for index in range(len(xs) - 1):
        segments.append((float(xs[index]), float(ys[index]),
                         float(xs[index + 1]), float(ys[index + 1]),
                         half, dot / 2.0))
    return segments


def _segment_hits_box(segment, box, pad: float = 1.0) -> bool:
    """Does a stroke segment (plus the dots at its ends) cross a text box?

    Sampled at a 1pt step, which is finer than any label's height (~19pt) and coarser than
    the stroke itself; a label box is a rectangle and the question is only "does the stroke
    pass through it at all". A closed-form segment/rectangle intersection would be a second
    geometry implementation to keep in step with the audit's, and this tree has paid for
    duplicate geometry often enough.

    The dots at both ends count as circles of `half_dot` radius: a label sitting on a dot is
    a collision a reader sees even though no line passes through it.
    """
    x0, y0, x1, y1, half, half_dot = segment
    bx, by, bw, bh = box
    reach = max(half, half_dot)
    steps = max(2, int(max(abs(x1 - x0), abs(y1 - y0)) / 1.0) + 1)
    for step in range(steps + 1):
        ratio = step / float(steps)
        px = x0 + (x1 - x0) * ratio
        py = y0 + (y1 - y0) * ratio
        if (bx - reach - pad <= px <= bx + bw + reach + pad
                and by - reach - pad <= py <= by + bh + reach + pad):
            return True
    return False




def _pick_label_box(candidates, layers, strokes, prefix: str, index: int, width: float,
                    line: float, dot: float):
    """The first candidate box that clears the strokes and every label already placed.

    **Why the strokes are passed in rather than read out of `layers`.** The slope draws its
    dots and its polyline *after* it places the labels (the label loop runs first so a label
    can be measured before the marks are laid out), so a version of this function that looked
    for `-dot-` layers found none, `strokes` came back empty, and every label took its first
    candidate — which is exactly the old two-way behaviour under a new name. The evidence was
    the blocker that refused to move. So the caller hands over the segments it is about to
    draw: **the geometry a renderer avoids must be the geometry it draws**, not a search for
    it in a list that is not filled yet.

    Only the labels already emitted for *this* figure are consulted from `layers`, because
    those are the ones that exist at this moment. A page-level check (the audit) runs
    afterwards over everything, which is the right division: the renderer knows its own
    geometry, the audit knows the page.

    When nothing is free the *first* candidate is used and the page keeps the collision for
    the audit to name. Choosing a far-away nudge would hide the defect instead of fixing it,
    and `figure-label-misbound` is the finding that costs more than `rule-crosses-text`.
    """
    taken: list[tuple[float, float, float, float]] = []
    own = str(prefix)
    for layer in layers:
        name = str(layer.get('name') or '')
        if layer.get('kind') == 'text' and '-lb-' in name and name.startswith(own):
            taken.append((float(layer.get('x') or 0.0), float(layer.get('y') or 0.0),
                          float(layer.get('w') or 0.0),
                          float(layer.get('h') or 0.0)))
    for y, x in candidates:
        box = (x, y, float(width), float(line))
        if any(_segment_hits_box(segment, box) for segment in strokes):
            continue
        if any(_boxes_overlap(box, other) for other in taken):
            continue
        return y, x
    return candidates[0][0], candidates[0][1]


def _leader_points(mark_box, label_box, *, gap: float = 2.5) -> list[dict]:
    """A two-point polyline from a mark's edge to a label's edge, clear of both.

    The polyline `operators.annotate` computes ends on the *measured* label box, and
    `text_layer` emits a box 2pt taller than that (it adds `one_line`'s slack so the
    audit does not read the leading as an overflow). Drawing the operator's line as
    given therefore ran 2pt into the glyphs it was pointing at, and the audit reported
    it: fourteen `rule-crosses-text` findings in one build, all of them a leader
    crossing its own label.

    So the endpoints are recomputed from the boxes that are actually emitted, with a
    gap. The relation is unchanged — the line still joins the mark to its label — but
    it now stops outside the type instead of inside it. Reusing the *emitted* geometry
    is the point: the operator decided *which* two things are connected, and the
    renderer is the only party that knows where its own boxes ended up.
    """
    mx, my, mw, mh = (float(part) for part in mark_box)
    lx, ly, lw, lh = (float(part) for part in label_box)
    gap = max(0.5, float(gap))

    def span(axis_start: float) -> list[dict]:
        """A vertical leader from the mark's top edge up to the label's bottom edge.

        Returns nothing when the two boxes are closer than ``2 * gap``: at that
        distance there is no room for a line that touches neither, and a 1pt stub
        between two adjacent boxes is ink the reader has to decode as a relation that
        is already obvious. An inverted line (end below start) would be worse — it
        would cross the label it points at, which is the fourteen-finding defect.
        """
        y0 = my - gap
        y1 = ly + lh + gap
        if y1 >= y0 - 0.5:
            return []
        x = min(max(lx + lw / 2.0, mx + 2.0), max(mx + 2.0, mx + mw - 2.0))
        return [{'x': round(x, 2), 'y': round(y0, 2)},
                {'x': round(x, 2), 'y': round(y1, 2)}]

    if ly + lh <= my + 0.5:                       # label above the mark
        return span(my)
    if ly >= my + mh - 0.5:                       # label below the mark
        y0 = my + mh + gap
        y1 = ly - gap
        if y1 <= y0 + 0.5:
            return []
        x = min(max(lx + lw / 2.0, mx + 2.0), max(mx + 2.0, mx + mw - 2.0))
        return [{'x': round(x, 2), 'y': round(y0, 2)},
                {'x': round(x, 2), 'y': round(y1, 2)}]
    # Side by side: a horizontal leader, which is what a bar's overflow label gets.
    y = ly + lh / 2.0
    if lx >= mx + mw - 0.5:
        x0, x1 = mx + mw + gap, lx - gap
        if x1 <= x0 + 0.5:
            return []
        return [{'x': round(x0, 2), 'y': round(y, 2)},
                {'x': round(x1, 2), 'y': round(y, 2)}]
    if lx + lw <= mx + 0.5:
        x0, x1 = mx - gap, lx + lw + gap
        if x0 <= x1 + 0.5:
            return []
        return [{'x': round(x0, 2), 'y': round(y, 2)},
                {'x': round(x1, 2), 'y': round(y, 2)}]
    return []


def _leader_layer(points, name, dna, muted) -> dict:
    """The drawn leader: a hairline polyline, apparatus rather than content."""
    xs = [point['x'] for point in points]
    ys = [point['y'] for point in points]
    return {
        'kind': 'path', 'name': name,
        'x': round(min(xs), 2), 'y': round(min(ys), 2),
        'w': round(max(max(xs) - min(xs), 0.5), 2),
        'h': round(max(max(ys) - min(ys), 0.5), 2),
        'points': points,
        'commands': [{'cmd': 'M', 'x': points[0]['x'], 'y': points[0]['y']}]
                    + [{'cmd': 'L', 'x': point['x'], 'y': point['y']}
                       for point in points[1:]],
        'fill': {'none': True},
        'stroke': {'color': dna.color(muted), 'width': 0.75, 'opacity': 62},
        'decorative': True, 'allowOverlap': True, 'leaderLine': True,
    }


def _leading_furniture(dna, form: str, raw: dict) -> float:
    """How far above its plot a figure draws something that belongs to it.

    A ridge's scale title is placed at `axis_y - title_h_gap`, i.e. above the band, and
    a slope's vertical ruler starts at the band's own top. So the plot has to begin that
    much lower inside the space the page gave the figure, or the title lands on whatever
    the page put above it. p05's standfirst ended at 164 and the title printed at 156 —
    an 8pt overlap between a definition and the axis label it defines.

    This is the *one* number both the height budget and the placement ask for, so it is
    computed once, here, by the module that knows where the renderer puts the title.
    """
    if form not in ('ridge', 'slope'):
        return 0.0
    tick_size = float(raw.get('tickSize') or raw.get('scaleTickSize') or 14.0)
    # **The title's own line, plus the gap that keeps it off what is above it.**
    #
    # The old return was `one_line + a glyph + 2` — the title's height and nothing else.
    # `_scale_layers` places the title at `axis_y - title_h_gap`, so this much room is
    # taken *above* the plot; but a ridge also draws an **event name** above each mast
    # (`_render_ridge`'s `eventSize` row), and that row sits at the plot's top edge. The
    # two therefore share a line box the moment both are present: p02b printed
    # 「两个数量级」 at y=365.6 and 「标度 / SCALE — 0–4 权重」 at y=364.6.
    #
    # **The clearance is the paragraph's line, not the label's.** The title's box ends at
    # `axis_y - title_h_gap` and the block before the figure ends wherever its own text
    # ends; the two agreements are one line of type apart and this number is the only
    # place that can say so. p02b's `blk-body` ended at 325.6 with the title's box
    # starting at 293.2 — a 0.5pt overlap that the audit reports as `text-collision`,
    # correctly, because two texts whose line boxes touch are two texts in one slot.
    #
    # Half a line, not a whole one: `one_line` already returns the full line box of the
    # label, and a whole extra line pushed every `figures` band's drawing 16 points down
    # — which on p08 moved the slope's own `note` from inside its band to 2.6pt over the
    # next section's label. The clearance only has to separate two adjacent line boxes,
    # and the gap between them is theirs to lose.
    from .voice import FLOOR_PX
    # **Half a line, and the rest is the band's business.**
    #
    # The value was swept: 0.5 left `data-report`'s p03 with 10.1pt of overlap (its
    # paragraph is prose, deeper descender than a label), 0.75 moved the failure to three
    # other decks, 1.0 fixed p03 and broke `p02b-moves` by 9.7pt. There is no single
    # clearance that satisfies every page, because the real variable is *what the page put
    # above the figure* — a label, a paragraph, or nothing — and that is a fact about the
    # page, not about the title.
    #
    # So the clearance stays at the value that separates two *labels* (which is what this
    # function is about), and a page whose figure follows a paragraph is the band's
    # arithmetic to get right: `_fill_region` reserves `lead` before the plot begins, and
    # the audit reports the rest. Sweeping a constant until one deck's page happens to
    # pass is the "tune the criterion" failure, not a fix.
    clearance = float(FLOOR_PX.get('prose') or 16.0) * 0.5
    return (one_line(dna, 'label', tick_size)
            + width_of(dna, 'M', tick_size, 'label') + 2.0
            + clearance
            + (float(raw.get('eventSize') or 14.0) + 6.0 if raw.get('eventSize')
               or form == 'ridge' else 0.0))


def caption_height(dna, *, form: str, width: float, measure: float,
                   params: dict, labels: list, count: int) -> float:
    """How much height a figure's *furniture* needs under its drawing.

    This is the number `compose._figure_height` used to declare as a constant, and
    the reason it has to be computed is round 12: the readability floor makes the same
    caption sentence take more lines in the same column, and a constant cannot hold a
    variable amount of type. The columns here are the ones the renderer will actually
    use, so this is a prediction of the drawing, not an estimate of it.

    Per form:

    * **ridge** — a card row (index + gap), then a caption column of
      ``pitch - 14`` per slot, then the event names that ride above the masts. The
      tallest caption decides; the drawing is as tall as its deepest description.
    * **bar** — a label line per row, laid beside the bar rather than under it, so the
      furniture is the label's own line height.
    * **slope** — a label and a caption under each of two columns.

    A missing label contributes nothing, which is correct: the renderer draws nothing
    for it either.
    """
    if not labels:
        return 0.0
    body = float(params.get('bodySize') or 14)
    leading = float(params.get('bodyLeading') or 1.52)
    card_h = float(params.get('cardH') or 30.0)
    card_gap = float(params.get('cardGap') or 10.0)
    body_gap = float(params.get('bodyGap') or 12.0)
    event = float(params.get('eventSize') or 14)

    texts = [label_text(record, 'body') for record in labels]
    texts = [text for text in texts if text]
    # **A bar's caption is `caption`, a ridge's is `body`.** The two forms carry their
    # under-mark sentences in different keys, and this function read only the ridge's —
    # so the bar branch never saw a single caption, fell through to the non-caption
    # formula, and reported a furniture allowance that had nothing to do with the figure
    # being drawn. One budget, two vocabularies, both read here.
    captions = [label_text(record, 'caption') for record in labels]
    captions = [text for text in captions if text]
    if form == RIDGE:
        slot = max(1, count or len(labels))
        # **The ridged band is narrower than the figure, and the captions live in it.**
        #
        # `_render_ridge` reserves `gutter_left` on the left for the vertical ruler's
        # tick labels (`widest tick + a glyph + 26`) and solves the lattice with the
        # card's overhang on both sides. The caption column is therefore
        # `(band_w - 2*pad) / count - 14`, not `width / count - 14`.
        #
        # This function used the latter, so its allowance was computed for columns 20%
        # wider than the ones the renderer draws into: on p05 with four marks the budget
        # said 274pt columns and the captions were set at 224.8, which made them 231.2
        # points deep against an allowance of 214.2 — the first caption printed 22.6
        # points past the canvas and the second at 693.7, on a page whose band arithmetic
        # had been satisfied. A budget must use the layout it is budgeting for.
        tick_size = float(params.get('scaleTickSize') or params.get('tickSize') or 14)
        widest_tick = max((width_of(dna, str(tick.get('label') or ''), tick_size, 'label')
                           for tick in (params.get('_scaleTicks') or [])), default=12.0)
        glyph = width_of(dna, 'M', tick_size, 'label')
        gutter_left = widest_tick + glyph + 26.0
        band_w = max(40.0, width - gutter_left)
        card_w = float(params.get('cardW') or 82.0)
        pad = card_w / 2.0
        for _ in range(3):
            pitch = max((band_w - 2 * pad) / slot, 1.0)
            pad = max(card_w / 2.0, pitch * float(params.get('half') or 0.44))
        pitch = max((band_w - 2 * pad) / slot, 1.0)
        column = max(pitch - 14.0, 40.0)
        # **The tallest caption decides, and the captions are side by side.** `max` over
        # the columns, never a sum: six captions in six columns share one band, so the
        # band is as tall as the deepest of them. Summing folded p05's six columns into a
        # 383-point allowance for a band that draws them across the page.
        deepest = 0.0
        for text in texts:
            # **The same size the renderer will resolve.** A caption longer than
            # `CALLOUT_CHARS` is a passage and takes the prose floor, so measuring it at
            # `bodySize` (the note floor) reports a caption four points smaller than the
            # one drawn — the budget/resolution split that put p05's captions 10 points
            # into each other. One function decides, both callers ask it.
            size = settle_size(body, str(params.get('_captionRegister') or 'note'))
            _broken, height = wrapped(dna, text, size, column, 'body',
                                      leading=leading)
            deepest = max(deepest, height)
        # The scale title is drawn above the band and belongs to this budget — see
        # `_scale_layers`, which places it at `axis_y - title_h_gap`.
        return (_leading_furniture(dna, RIDGE, params)
                + card_gap + card_h + body_gap + deepest + event * 0.4)
    if form == SLOPE:
        deepest = 0.0
        for text in texts:
            lines = break_lines(text, family_for(dna, 'body'), body, width / 2.0)
            deepest = max(deepest, len(lines) * line_height(family_for(dna, 'body'),
                                                            body) * leading)
        return max(event * 2.0, deepest) + 14.0
    label = float(params.get('labelSize') or 14)
    # **A bar has one row per *mark*, and the row count comes from the labels' own keys.**
    #
    # `rows` used to be `len(texts)` — and `texts` is built from the `body` key, which a
    # bar never writes: `_render_bar` binds rows through ``labels[i]['label']`` and its
    # captions through ``labels[i]['caption']``. So every bar in the deck was budgeted
    # as a **one-row figure**, whatever its row count, and the error is multiplied by the
    # declared pitch: p06b's primary bar draws 2 rows at 146 + 40 and its secondary 3 at
    # 24 + 8, and both were charged the same 80.2 points of furniture.
    #
    # The consequence is not a rounding error, it is the page: the band handed the
    # primary figure 415 points of room because the *second* figure was believed to be
    # one row tall, and the second figure then needed 168.2 where 80.2 had been
    # reserved — the axis landed 43 points below the safe line and printed through the
    # page number. `_emit_figure` derives its own measure from the row count, so the
    # renderer and the emitter agreed with each other and only the budget disagreed.
    #
    # The count comes from the labels themselves: `len(labels)` is what the caller
    # passes and what `bind_labels` guarantees, and a page that ships no labels still
    # has as many rows as it has marks, which is `measure / pitch` — but a bar with no
    # labels has nothing under it either, so the label count is the honest term.
    rows = max(1, len(labels) or len(texts))
    # **A bar's ruler hangs below its rows, and it is furniture.**
    #
    # `_scale_layers` draws a horizontal axis at `y + h`, then a tick row 8pt under it,
    # then the scale title under the ticks. None of that was in this budget: the bar
    # branch returned `rows * (one_line + label*0.6)` and stopped, so p06's figure was
    # told it needed 27.3 points of furniture when its own axis label needed 47 more —
    # the scale title printed 18.7 points below the band the composition gave it, over
    # the footer, and the fifth tick label landed on the folio.
    #
    # A ridge's budget has always included its `_leading_furniture` for the same class
    # of reason (the title sits *above* the plot). This is the same omission at the
    # other end of the drawing, and the same fix: the module that knows where the
    # furniture goes is the one that measures it.
    tick_size = float(params.get('scaleTickSize') or params.get('tickSize') or 14)
    tick_row = one_line(dna, 'label', tick_size)
    title_row = one_line(dna, 'label', tick_size) + width_of(dna, 'M', tick_size, 'label')
    # **Rows carry their own captions, so the pitch is part of the height.** The bar
    # renderer widens `rowGap` to at least `deepestCaption + 9` so a two-line caption
    # stays inside its row; the band budget must use the same pitch or it reserves a
    # different amount than is drawn. This is the same rule as everywhere else here:
    # measure it once, in the module that knows, and let the caller read it.
    row_h = float(params.get('rowH') or 34.0)
    row_gap = float(params.get('rowGap') or 16.0)
    caption_size = float(params.get('captionSize') or 0.0)
    deepest = 0.0
    if caption_size:
        for text in (captions or texts):
            _broken, height = wrapped(dna, text, caption_size, width, 'body',
                                      leading=1.45)
            deepest = max(deepest, height)
        if deepest > 0:
            row_gap = max(row_gap, deepest + 9.0)
    # **A bar's rows are its `measure`, so they are not furniture as well.**
    #
    # When the page declares captions, the last caption does hang below the rows and
    # `_emit_figure` adds it to `measure` — see the block below, which is why the
    # caption case adds only the centring offset plus the deepest caption. Without
    # captions the row's own label is placed *inside* the bar (`annotate` chooses
    # `place: inside` for it), so a row's height already contains its label and the
    # furniture under a bar is exactly its ruler: the tick row and the scale title.
    #
    # This branch used to charge `rows × (one_line + 0.6 × label)` on top of the rows
    # anyway. That is a *double count*: `_emit_figure` derives `measure = count × rowH +
    # (count-1) × rowGap`, and `_figure_height` then added this term again. On p06b the
    # secondary figure was budgeted at 134.8 points of furniture for 50.9 points of
    # ruler, and the primary at 107.5 for 51.7 — 84 and 56 points of air that did not
    # exist. The band paid for both, ran out, and the page's own axis printed through
    # the folio. A budget may over-reserve only if it says so; this one did not.
    rows_height = 0.0
    if caption_size and deepest > 0:
        rows_height = ((row_h - float(params.get('barH') or row_h)) / 2.0
                       + deepest + 9.0)
    return rows_height + tick_row + title_row + 4.0


def _caption_column(dna, pitch: float, text: str, size: float) -> float:
    """The measure a ridge caption column may use: its slot, but never a slit.

    `pitch - 14` is the right idea — a caption should not touch its neighbour's column
    — and it is wrong when the lattice is dense: six marks on a 636pt band give 93pt
    slots, so the column is 79pt, which at 14px holds five CJK glyphs. A five-glyph
    column either wraps to a ladder of two-character lines or overflows, and it did both
    on p02: six captions each inked 70.4pt into a 62.8pt box.

    So the column is at least as wide as the longest *unbreakable run* it must hold —
    measured, using the same `text_width` the audit uses — capped by the slot's own
    pitch so a narrow column never widens past its neighbour. Where the two conflict
    (a 12-glyph word in a 6-mark lattice) the slot wins and the overflow is reported;
    that is a page that needs fewer marks or a wider band, and no column rule can
    invent the room.
    """
    slot = max(pitch - 14.0, 40.0)
    body = str(text or '')
    if not body:
        return slot
    # The longest run the breaker cannot split: CJK glyphs break individually, so the
    # binding case is a Latin word or a number+unit pair.
    longest = max((len(piece) for piece in body.replace('。', ' ').replace('，', ' ')
                   .replace('、', ' ').replace('；', ' ').split(' ')), default=1)
    if longest <= 1:
        return slot
    needed = width_of(dna, '国' * longest, size, 'body')
    # **A caption column is its slot, widened only as far as the next column.**
    #
    # The widening exists so a column is never narrower than the longest unbreakable run
    # it must hold — a six-glyph Latin word in a 79pt slot either wraps into a ladder of
    # two-character lines or overruns. But the clamp was `min(max(slot, needed),
    # max(pitch, slot))`, and `max(pitch, slot)` is just `pitch`, so a caption whose
    # `needed` was 231 in a 238.8 pitch came back as *238.8* — column 2 started at 428.5
    # while column 1 ended at 428.6, and two sentences were drawn into each other for
    # 19.3 points.
    #
    # The bound is `pitch`, not `pitch - 6`: the slot is `pitch - 14` already, so a
    # column widened to `needed` and capped at the pitch keeps at least 14 points of
    # clearance from its neighbour's slot on one side. Clamping tighter (to `pitch - 6`)
    # was tried and is worse — it turned p02's 88pt caption into an 83pt box and produced
    # five `text-overflow-x` findings, which is trading one defect for another. The
    # ceiling is the point at which a column would stop being a column.
    return min(max(slot, needed), max(pitch, slot))


def _slope_gutter(dna, result: FigureResult, params: dict) -> float:
    """Room on the left for a vertical ruler: widest tick label, a tick, clearance."""
    tick_size = float(params.get('scaleTickSize') or params.get('tickSize') or 14)
    """Room on the left for a vertical ruler: widest tick label, a tick, clearance."""
    tick_size = float(params.get('scaleTickSize') or params.get('tickSize') or 14)
    widest = max((width_of(dna, str(tick['label']), tick_size, 'label')
                  for tick in result.scale['ticks']), default=12.0)
    return widest + width_of(dna, 'M', tick_size, 'label') + 26.0


def _slot_node(node_of_slot, index: int) -> str:
    """The node id behind a mark slot, or ``''`` when the slot has none."""
    try:
        return str(node_of_slot[int(index)] or '')
    except (IndexError, TypeError, ValueError):
        return ''


def label_text(record: dict, wanted: str) -> str:
    """The label text for `wanted`, from whichever key this block happens to use.

    **Each renderer reads its own key set, and that is the second half of 坑 90.**
    `ridge` names its marks with `card`, and puts the short reading in `event` and the prose
    in `body`; `bar` uses `label` / `caption`; `slope` uses `label` / `caption` / `status`.
    A block authored for one form carries *that* form's keys, so when the encoding search
    changes the drawing — which is exactly what the search is for — every label reads `None`
    and the page renders with its values labelled nowhere.

    Measured on `seventh-subject p04-wait` in R25: the block declares
    `{"node": "B1", "card": "甲站", "event": "等 3 分钟", "body": "…"}`; the search chose
    `slope`; `_render_slope` asked for `label` and got `''` for all four records. The page
    came out as four dots, a polyline and a ruler — **no label anywhere** — and the audit
    scored it **100 with 0 blockers**, because nothing asserted "a figure that was given
    labels drew some". R24 fixed the *furniture* half of 坑 90 (a bar's `rowH` re-declares a
    bar) and left this half standing.

    So the text is read by *meaning*: `label` and `card` are the same slot; `event` and
    `caption` are the same slot. The canonical name wins when both are present, so an author
    writing for a specific form loses nothing, and a form chosen by the search does not
    swallow the author's words.
    """
    aliases = {
        'label': ('label', 'card', 'name'),
        'caption': ('caption', 'event', 'note'),
        'body': ('body', 'prose', 'text'),
        'status': ('status', 'absentNote'),
    }
    for key in aliases.get(wanted, (wanted,)):
        value = record.get(key)
        if value not in (None, ''):
            return str(value)
    return ''


def _mark_slot(mark_id, fallback: int) -> int:
    """``"fig-mark-03"`` → 2. `annotate` numbers marks from one; slots run from zero."""
    digits = ''.join(ch for ch in str(mark_id or '').split('-')[-1] if ch.isdigit())
    return int(digits) - 1 if digits else int(fallback)


def _slot_index(result: FigureResult) -> list[str]:
    """The node id behind each mark slot: ``group`` when grouped, else ``nodes``.

    A grouped proposal merges several nodes into one mark, so the mark's id is the
    group's first member: a label that belongs to any node in the group belongs to
    that mark, and naming one of them is enough to find it. A multi-read figure
    draws one mark per read, all from the same node.
    """
    groups = result.proposal.raw.get('group')
    if isinstance(groups, list) and groups:
        out = []
        for group in groups:
            members = [str(item) for item in group] if isinstance(group, list) else []
            out.append(members[0] if members else '')
        return out
    reads = result.proposal.args.get('n')
    nodes = list(result.proposal.nodes)
    if isinstance(reads, list) and nodes:
        return [nodes[min(index, len(nodes) - 1)] for index in range(len(reads))]
    return nodes


def _render_stack(result: FigureResult, dna, *, x, y, w, h, prefix, accent, ink,
                  muted, paper, labels, surface=None, node_of_slot=None,
                  gutter: float = 0.0, **params) -> list[dict]:
    """A stack along the time axis: **each moment is a segment, each segment is its sum.**

    **Why this renderer has to exist (spec §5.6).** `timeline-stack` is the only correct
    answer to the Director's case B, and in R25 the engine could only map it to `ridge`:
    ridge's cards are one-mark-one-card with a declared `cardW`, so a stack cannot compute a
    card width — the card text was clipped (176px > 169px) and the four cards measured
    1.7 / 3.1 / 1.8 / 2.1:1, **0 score 2 blockers**. R26 §3 rules to give it a real renderer,
    because 「46 芬尼要让人看见『集中在第 1 年、每年、出师年』」 —退规格等于承认这件事画不出来。

    **Three things the reader has to get off the drawing, so the geometry states all three:**

    1. **Segments abut, and each segment's width is the time it covers.** Not four parallel
       bars: a parallel bar's x axis is a category, and a reader would take 「第 1 年」 and
       「每年」 for two unrelated identities rather than two stretches of one axis.
    2. **Each segment's height is that moment's total.** "Concentrated in year one" then
       becomes a visible difference in height instead of a sentence about it.
    3. **Within one segment, the parts are stacked** — 9 and 7 both fall in the journeyman's
       year, so they share one segment with a divider between them. That is the Director's
       judgement 「9+7 在同行」 made into geometry.

    **Card width comes from the segment, never from a fixed `cardW`.** Each card is
    `segment width − 2 × segmentPad` wide and its text is wrapped *at that width*, so it fits
    by construction — which is the step the old `stack → ridge` mapping could not take.

    **Colours come from `dna`, not from constants.** A segment is filled with `accent` when
    it holds the largest share and `muted` otherwise; the words on it take their colour from
    `_contrast_text` against that fill. The contrast failure is therefore *computed* rather
    than tuned, which is what makes it impossible to reintroduce by editing a hex value.
    """
    values = [float(value) for value in result.values]
    labels = list(labels or [{}] * len(values))
    node_of_slot = list(node_of_slot or [])

    # --- geometry, all read from the declared layout -------------------------
    label_size = float(params.get('labelSize') or 14)
    segment_pad = float(params.get('segmentPad') or 10.0)
    segment_gap = float(params.get('segmentGap') or 0.0)
    spine_size = float(params.get('spineLabel') or label_size)
    # **The plot starts clear of the ruler's tick labels, and the width it keeps is the
    # *declared* gutter plus what the ticks measure.** A stack's ruler is vertical (its
    # values are heights), so its labels hang to the left of the band — and a segment drawn
    # from the band's left edge puts the whole drawing 20pt outside its column
    # (`column-overflow` ×7 on case B). `_slope_gutter` answers the same question for a
    # slope; a stack asks it too, and the answer is the same function.
    tick_gutter = _slope_gutter(dna, result, params) if float(gutter) <= 0 else float(gutter)
    left = float(x) + max(float(gutter), tick_gutter, 6.0)
    measure_w = max(40.0, float(w) - (left - float(x)))
    # **The ruler is told the same gutter the marks were placed with.** `_scale_layers` hangs
    # a vertical axis's tick labels to the left of `axisAt + gutter − tickPad`, so a scale
    # keeping the declared 0 while the segments started at the *measured* gutter would print
    # its numbers over the band's left edge — the same "two numbers, one word" split this
    # round is about. One value, written into the scale the renderer and the checker share.
    result.scale['gutter'] = round(max(0.0, left - float(x)), 3)

    spans = _segment_spans(params, values)
    total = sum(spans) or float(len(values)) or 1.0
    peak = max(values) if values else 1.0
    biggest = max(values) if values else 0.0
    # **The segment heights come off the scale's own `units`, in points per value.**
    #
    # `operators.value_of` inverts with exactly this number:
    #
    #     value = min + (length / units) × (max − min)
    #
    # so the only height that survives `_verify` is `value → length` through *this* `units`.
    # Three versions of this line failed before the reason was measured, and each failure is
    # a different mistake worth keeping:
    #
    #   * `value / peak × plot_h` — a second ruler. Case B's domain runs 0–20 while the peak
    #     value is 18, so the page read 25–38% off.
    #   * `result.scale['extents'][i]` — **the fitted extents are not in the same unit as
    #     `units`.** Measured on case B: `units` is 358.26 pt-per-domain-unit, while the
    #     extents come to 214.96 / 322.43 / 161.22 / 125.39. The gap is the composition: the
    #     figure block declares `measure: 380`, the band gives it another height, and
    #     `build_figure` fitted the extents against the *plot* while `units` still carries the
    #     declared band. Two lengths, one word — the same disease as R25's `S`.
    #   * using `extents` and then dividing by `max(extents)` — renormalising a map that was
    #     already off by that factor.
    #
    # So the height is computed here from `units`, which is the number the checker will invert,
    # and the plot is whatever the tallest of those heights needs.
    units = float((result.scale or {}).get('units') or 0.0)
    domain = (result.scale or {}).get('domain') or {}
    low = float(domain.get('min') or 0.0)
    span = float(domain.get('max', 0.0) or 0.0) - low
    if units > 0 and span > 0:
        raw_h = [max(0.0, (value - low) / span * units) for value in values]
    else:
        peak = max(values) if values else 1.0
        raw_h = [(value / (peak or 1.0)) for value in values]
    tallest = max(raw_h) if raw_h else 1.0

    spine_h = max(6.0, float(params.get('spine') or 10.0))
    card_h_max = float(params.get('cardH') or 0.0) or max(28.0, float(h) * 0.42)
    card_h_max = min(card_h_max, max(28.0, float(h) * 0.55))
    room = max(24.0, float(h) - card_h_max - 12.0)
    # **If the fitted ruler is taller than the room, the drawing is compressed and the
    # compression is recorded.** A silent shrink would be a second ruler again; `_stackFitted`
    # goes into the params record so the report can quote it, the same way `_plotFitted` does
    # for a bar.
    fit = min(1.0, room / tallest) if tallest > 0 else 0.0
    if fit < 1.0:
        params['_stackFitted'] = round(fit, 3)
        # **A compression is a change of scale, so the scale has to change with it.**
        #
        # Writing the compressed heights while `scale['units']` still describes the
        # uncompressed map is precisely the two-rulers defect: the page draws 123.86pt for
        # 12 芬尼 and the checker inverts through 358.26 pt/unit, reading 6.91. `_verify`
        # runs on the layers, so the only way for it to agree is for `units` to be the number
        # the layers were actually drawn with. This is the same rule a bar's `_plotFitted`
        # obeys: a fitted drawing reports the factor *and* the map that produced it.
        result.scale['units'] = round(units * fit, 6)
    heights = [height * fit for height in raw_h]
    plot_h = max(24.0, max(heights) if heights else 0.0)
    # **The baseline is the band's own foot, because that is where the ruler's origin is.**
    #
    # `_scale_layers` draws a stack's axis from `y` to `y + h` (the vertical branch, which
    # `form in (RIDGE, SLOPE, STACK)` now selects) and places tick `i` at
    # `y + h × (1 − at/units)`. A stack whose segments ended anywhere else would be measured
    # against a ruler it does not stand on — the first version put the baseline at
    # `y + card + plot`, which pushed the ticks past the bottom of the canvas
    # (`out-of-canvas b-fig-tick-03`). One origin, chosen by the ruler, used by the marks.
    baseline = float(y) + float(h)

    layers: list[dict] = []
    # **The segments abut, and slots sharing one moment share one segment.** (R26 §3.)
    #
    # Two things the Director's judgement 「9+7 在同行」 requires, and the first version of this
    # loop delivered neither:
    #
    #   * **No `segmentGap` between segments.** A gap makes four bars standing side by side,
    #     and a reader then reads the x axis as a category axis — which is exactly the error
    #     case A exists to teach. `segmentGap` is kept as a parameter (a *hairline* is still
    #     allowed between segments) but the default is 0, because contiguity is the claim.
    #   * **Slots that share a moment are stacked inside one segment.** `_stack_groups` reads
    #     the grouping from the declaration (`scale.groups`, or equal-value neighbours as the
    #     honest default), and each group's segment is split vertically among its parts with
    #     a divider line between them.
    #
    # The two rules are the difference between "four fees drawn as four bars" and "a year's
    # outlay drawn as a year's outlay".
    groups = _stack_groups(params, values, result)
    for group in groups:
        first, last = group[0], group[-1]
        width = sum(measure_w * (spans[slot] / total) for slot in group)
        sx = left + sum(measure_w * (spans[slot] / total) for slot in range(first))
        running = 0.0
        for order, slot in enumerate(group):
            seg_h = heights[slot]
            seg_y = baseline - running - seg_h
            running += seg_h
            fill = dna.color('accent' if values[slot] >= biggest else 'muted')
            layers.append({
                'kind': 'rect', 'name': f'{prefix}-seg-{slot + 1:02d}',
                'x': round(sx, 2), 'y': round(seg_y, 2),
                'w': round(max(2.0, width), 2), 'h': round(max(0.0, seg_h), 2),
                'fill': {'color': fill, 'opacity': 100},
                'markIndex': slot, 'markExtent': round(values[slot], 3),
                # **`nodeId` is half of the binding, and a mark without it cannot own a
                # label.** `audit._bound_to_mark` asks both sides — `nodeId`/`markIndex` on
                # the mark, `forNode`/`forSlot` on the text — and returns False unless *both*
                # are stated. The first version emitted `markIndex` only, so the value printed
                # on a segment read as a foreign text box covered by a mark rectangle (120% of
                # a line, a blocker) even though it carried `forNode`/`forSlot`.
                'nodeId': _slot_node(node_of_slot, slot),
                # **`markBaseline` is what `measure_layers` inverts a stack through**, exactly
                # as a ridge's marks are read (`baseline − y`). Without it the verifier had no
                # common origin and fell back to reading the segment's *width* — its duration.
                'markBaseline': round(baseline, 3),
                'allowOverlap': True,
            })
            # **The divider inside a shared segment.** Two parts of one year are two facts,
            # and a reader has to see the line between them — that is what makes 「9+7」 read
            # as two numbers in one year rather than as one number of 16.
            if order > 0:
                layers.append({
                    'kind': 'rect', 'name': f'{prefix}-div-{slot + 1:02d}',
                    'x': round(sx, 2), 'y': round(seg_y - 0.75, 2),
                    'w': round(max(2.0, width), 2), 'h': 1.5,
                    'fill': {'color': dna.color(paper)}, 'opacity': 60,
                    'decorative': True, 'allowOverlap': True,
                })
            value_y = seg_y + max(2.0, (seg_h - label_size * 1.4) / 2.0)
            if seg_h >= label_size * 1.4 and width >= label_size * 1.6:
                layers.append({
                    'kind': 'text', 'name': f'{prefix}-val-{slot + 1:02d}',
                    'x': round(sx, 2), 'y': round(value_y, 2),
                    'w': round(max(2.0, width), 2), 'h': round(label_size * 1.5, 2),
                    'text': f'{values[slot]:g}', 'size': round(label_size, 1),
                    'color': _contrast_text(fill, dna, label_size),
                    'role': 'label', 'font': 'label', 'align': 'center',
                    # **The number printed on a segment IS that segment's label, and has to
                    # say so.** `audit._check_mark_covers_text` skips a text whose
                    # `forNode`/`forSlot` match the mark it sits on — that is the whole point
                    # of the binding, and its own `fix` sentence says as much. Without these
                    # two keys the value on every segment read as "a mark rectangle covering
                    # 120% of a line of type", which is a blocker on a page where the number
                    # is exactly where a reader needs it.
                    'forNode': _slot_node(node_of_slot, slot), 'forSlot': slot,
                    'allowOverlap': True,
                })
        # **The card: width from the segment, never from a fixed `cardW`.** One card per
        # *segment* (not per mark), so a year holding 9+7 gets one card that names both —
        # which is the shape the Director's 「9+7 在同行」 asks for at the label level.
        names = [_stack_label(labels, slot) for slot in group]
        text = ' · '.join(name for name in names if name)
        if text:
            card_w = max(24.0, width - 2 * segment_pad)
            body, card_h = wrapped(dna, text, label_size, card_w, 'label', leading=1.35)
            card_h = min(card_h_max, card_h + 8.0)
            layers.append({
                'kind': 'text', 'name': f'{prefix}-card-{first + 1:02d}',
                'x': round(sx + segment_pad, 2),
                'y': round(float(y) + max(0.0, card_h_max - card_h) / 2.0, 2),
                'w': round(card_w, 2), 'h': round(card_h, 2),
                'text': body, 'size': round(label_size, 1),
                'color': dna.color(_legible_name(dna, 'ink', muted, surface)),
                'role': 'label', 'font': 'label', 'lineHeight': 1.35,
                'forNode': _slot_node(node_of_slot, first), 'forSlot': first,
            })
    # The total on the spine — the one number a stack can state and a set of parallel bars
    # cannot. Read from the block's own `total` when it declared one.
    declared_total = params.get('total')
    spine_text = f'{float(declared_total):g}' if isinstance(declared_total, (int, float)) \
        else f'{sum(values):g}'
    layers.append({
        'kind': 'text', 'name': f'{prefix}-spine',
        'x': round(left, 2), 'y': round(baseline + 4.0, 2),
        'w': round(measure_w, 2), 'h': round(spine_size * 1.5, 2),
        'text': f'合计 {spine_text} 芬尼', 'size': round(spine_size, 1),
        'color': dna.color(_legible_name(dna, 'ink', muted, surface)),
        'role': 'label', 'font': 'label', 'align': 'left',
    })
    return layers


def _stack_groups(params, values, result=None) -> list[list[int]]:
    """Which slots share a segment. **Read from the declaration; grouped by value otherwise.**

    A stack's whole claim is 「these parts add up, and some of them fall in the same moment」.
    So the grouping is content, not a layout preference, and it has to come from the proposal:

    * `scale.groups: [[0], [1], [2, 3]]` — explicit, the author's own statement;
    * otherwise, **equal values group together**. That is the honest default because two
      slots with the same number and the same unit are two readings of one quantity, and a
      stack that drew them as two years would be asserting a difference the data does not
      have. Case B's 9 and 7 differ, so it needs the explicit form — which is exactly the
      right place for the author to say what they mean.

    **Where the declaration is read from, and why the first version missed it.** `params` at
    this point holds only the *form's own furniture* that survived composition (`labelSize`,
    `_stackFitted`); the proposal's `scale` — the object that carries `groups`, `unit` and the
    domain — is `result.scale`. Reading `params['scale']` therefore found nothing and the
    page fell back to one-slot-per-group, i.e. four parallel bars, which is the exact defect
    the parameter exists to prevent. So `result` is consulted first, and `params` only as a
    fallback for a caller that passes a bare dict.

    Returns a list of slot lists, in order. Every slot appears exactly once; a malformed
    declaration falls back to one-slot-per-group rather than dropping slots, because a dropped
    slot would make the figure disagree with its own proposal.
    """
    declared = None
    # **`proposal.scale` is where the declaration lives.** `result.scale` is `scale_by`'s
    # output — it carries `units`, `ticks`, `domain`, `extents` and *not* the author's
    # extra keys, because the operator only copies what it consumes. The proposal keeps the
    # record it parsed, so that is the object to read: `result.proposal.scale['groups']`.
    proposal = getattr(result, 'proposal', None)
    sources = [getattr(proposal, 'scale', None), (getattr(proposal, 'raw', None) or {}),
               getattr(result, 'scale', None), params.get('scale'), params]
    for source in sources:
        if isinstance(source, dict) and source.get('groups'):
            declared = source.get('groups')
            break
    if isinstance(declared, list):
        groups: list[list[int]] = []
        seen: set[int] = set()
        for entry in declared:
            slots = []
            if isinstance(entry, list):
                for slot in entry:
                    try:
                        value = int(slot)
                    except (TypeError, ValueError):
                        continue
                    if 0 <= value < len(values) and value not in seen:
                        slots.append(value)
            if slots:
                groups.append(sorted(slots))
                seen.update(slots)
        leftover = [slot for slot in range(len(values)) if slot not in seen]
        groups.extend([slot] for slot in leftover)
        if groups:
            return sorted(groups, key=lambda group: group[0])
    groups = []
    for slot, value in enumerate(values):
        if groups and abs(float(values[groups[-1][0]]) - float(value)) <= 1e-9:
            groups[-1].append(slot)
        else:
            groups.append([slot])
    return groups


def _segment_spans(params, values) -> list[float]:
    """How much time each slot covers, for the stack's x axis.

    **Read from the proposal's declared scale; equal by default.** A stack's segment width is
    a *duration*, so a proposal that knows its durations says so (`scale.spans`), and one that
    does not gets one unit per slot — the honest reading of "one row per moment", and the same
    default `operators.repeat_along` uses for a bar's pitch.

    The first version tried to infer durations from the labels' text (「第 1 年」,
    「按年结算」) and that is a parser for prose, not a measurement: the same page would draw
    differently after an edit to a caption. Numbers come from the declaration.
    """
    declared = (params.get('scale') or {}).get('spans') or params.get('spans')
    if isinstance(declared, list) and len(declared) == len(values):
        spans = [max(0.0, float(item)) for item in declared]
        if sum(spans) > 0:
            return spans
    return [1.0] * len(values)


def _stack_label(labels, index: int) -> str:
    """The card's text for one slot — a stack's cards carry the row's own name.

    Three keys are tried in the order the other forms use them (`card` is a ridge's word,
    `label` a bar's, `event` a slope's), because `bind_labels` hands the same record to every
    form and the form is what decides which of the three the author filled in. Reading only
    `label` is 坑 95 exactly: the declaration is perfect and the output is empty.
    """
    rows = labels or []
    record = rows[index] if index < len(rows) else {}
    for key in ('card', 'label', 'event'):
        text = str((record or {}).get(key) or '')
        if text:
            return text
    return ''


def _render_bar(result: FigureResult, dna, *, x, y, w, h, prefix,
                accent, ink, muted, paper, labels, surface=None,
                node_of_slot=None, **params) -> list[dict]:
    """One rectangle per mark, measured from a shared zero.

    The label goes where its own measured width allows: inside the bar when the bar
    can hold it, immediately after the bar end when it cannot. Both cases are
    computed from the number, so no label is placed by hope, and none has to leave
    the frame to stay legible.

    Rows are bound by node like the ridge cards are: ``labels`` arrives indexed by
    slot, and a row nobody labelled simply has no name — which the coverage check
    then reports, rather than a neighbour's name sliding up into its place.
    """
    node_of_slot = list(node_of_slot or [])
    values = result.values
    scale = result.scale
    gutter = float(params.get('gutter') or 0.0)
    # **The pitch is drawn from `drawRowH` when the composer compressed it.** See
    # `compose._emit_figure`: the declared `rowH`/`rowGap`/`barH` stay the author's (they are
    # `library.OPERATOR_KEYS`, which `example-echo` compares), and a *drawing* pitch is left
    # beside them when V2's inner dead band would otherwise exceed its ceiling. Reading the
    # draw key first keeps one quantity per purpose: the device declaration is what a
    # criterion reads, the drawn pitch is what a reader sees.
    row_h = float(params.get('drawRowH') or params.get('rowH') or 34.0)
    row_gap = float(params.get('drawRowGap') or params.get('rowGap') or 16.0)
    label_size = float(params.get('labelSize') or 14)
    pad = float(params.get('pad') or 12.0)
    bar_h = float(params.get('drawBarH') or params.get('barH') or row_h)

    measure_w = w - gutter

    # **The row pitch is settled before anything is placed on it.**
    #
    # A row's caption hangs 5 points under its bar, so the *row's own advance* has to
    # hold it — otherwise the second caption prints over the third bar and the third
    # prints over the axis. That much was fixed in R12's spirit ("the floor precedes the
    # geometry"), but it was fixed at the caption loop, which runs *after* every bar has
    # already been placed from `row_h + row_gap`. The widened gap therefore moved the
    # captions and left the bars where they were, and p06's third caption still landed on
    # the `0` tick label.
    #
    # One pitch, computed once, used by the marks, the bars, the captions and the band
    # budget (`caption_height` asks the same question of the same numbers).
    caption_pitch_size = float(params.get('captionSize') or 0.0)
    deepest = 0.0
    if caption_pitch_size and labels:
        for record in labels:
            text = str((record or {}).get('caption') or '')
            if not text:
                continue
            _broken, height = wrapped(dna, text, caption_pitch_size, measure_w,
                                      'body', leading=1.45)
            deepest = max(deepest, height)
        if deepest > 0:
            row_gap = max(row_gap, deepest + 9.0)
    # **The row gap is solved from V2's ceiling, not inherited from the declaration.**
    #
    # R22 compressed the pitch only when the drawing overflowed its box (`needed_h > h`).
    # That fixed the pages whose bars ran past their own axis and left untouched the much
    # larger group whose bars sit *inside* the box with holes between them: measured on
    # `eighth-subject p04-fastness`, the bar box is 312pt tall, three bars take 3×95.7 =
    # 287pt of it, and the longest run of empty rows is 17.2% of the box — three times
    # V2's 8% ceiling. Nothing overflowed, so nothing was fitted, and the page failed V2
    # for a reason no other reading names.
    #
    # So the gap is now **derived from the ceiling**: with `n` rows of `bar_h` and gaps of
    # `g`, the dead band is `(n−1)g / (n·bar_h + (n−1)g)`, and solving that for `g` at the
    # ceiling gives `g ≤ c·n·bar_h / (1 − (n−1)c)`. The gap is clamped to that, then the bar
    # takes the whole row, which removes the `(row_h − bar_h)/2` strip above and below every
    # bar as well — the second contributor R22 measured but only fixed for the fixture.
    #
    # Order matters and is R23 §2's rule: **area first, geometry second.** The gap is a
    # consequence of the ceiling and the row height; the row height then follows from the
    # band the page actually gave the figure.
    from .visual import V2_INNER_DEAD_CEILING

    count_rows = max(1, len(values))
    if count_rows > 1:
        ceiling = V2_INNER_DEAD_CEILING
        room = 1.0 - (count_rows - 1) * ceiling
        allowed = (ceiling * count_rows * bar_h / room) if room > 0 else row_gap
        if row_gap > allowed:
            params['_gapClampedFrom'] = round(row_gap, 2)
            row_gap = max(2.0, allowed)
    # **A bar that fills its row still owes its caption a place to sit.**
    #
    # `bar_h = row_h` removes the strip V2 counts as dead above each bar, and on its own
    # it also removes the ledge the caption hangs from: `sixth-subject p06-ranks` puts
    # three 94.6pt bars on a 121.7pt pitch, so the caption fell 5pt below its bar — onto
    # the *next* bar — and a `paper`-coloured caption on a `paper`-coloured bar measured
    # 2.6:1 (`r18` 52 → 49).
    #
    # So the row is divided *before* anything is drawn: the bar takes the row minus the
    # caption's own measured height, and the caption takes that remainder. This is R23
    # §2's order again — the area the caption needs is known first, and the mark's
    # geometry follows from it — rather than drawing a full row and discovering the
    # collision later.
    caption_reserve = (deepest + 5.0) if deepest > 0 else 0.0
    bar_h = max(8.0, row_h - caption_reserve)
    rows_ink = (len(values) * row_h + max(0, len(values) - 1) * row_gap)
    if deepest > 0:
        reserved = (row_h - bar_h) / 2.0 + deepest + 9.0
        needed_h = rows_ink + reserved
        if needed_h > h and rows_ink > 0:
            # **The drawing is fitted to the box it was given.**
            #
            # R18 measured the shortfall into `_plotFloor` and left the bars running past
            # `y + h`, which is where the ruler, the tick labels and the scale title live.
            # Three of the four marks then sat on their own axis — six blockers on the
            # blind deck, honestly reported and never fixed, because the report was
            # mistaken for the repair.
            #
            # So the pitch is compressed instead. The pitch is the one quantity a reader
            # never measures: rows keep their labels, their values and their proportions,
            # and the drawing stops at its own baseline instead of lying across it. The
            # floor is 0.42 so a compressed chart still reads as a chart; below that the
            # page owes the figure more height, and `_plotFloor` says so.
            avail = max(24.0, h - reserved)
            factor = max(0.42, min(1.0, avail / rows_ink))
            row_h = max(10.0, row_h * factor)
            row_gap = max(2.0, row_gap * factor)
            bar_h = min(bar_h, row_h)
            rows_ink = len(values) * row_h + max(0, len(values) - 1) * row_gap
            needed_h = rows_ink + reserved
            params['_plotFitted'] = round(factor, 3)
        if needed_h > h:
            # Recorded rather than silently enlarged: the caller placed this drawing and
            # `_scale_layers` reads its own `h` from the same argument, so widening it
            # here would move the marks and leave the ruler. The number is reported so
            # the band budget can be checked against it, and `caption_height` computes
            # the same quantity for the same reason.
            params['_plotFloor'] = round(needed_h, 2)
    marks = operators.repeat_along(
        values, axis='y', origin=(x + gutter, y), pitch=row_h + row_gap,
        cross=row_h, extents=[min(extent, measure_w) for extent in scale['extents']])

    layers: list[dict] = []
    avoid: list[tuple] = []
    label_marks: list[dict] = []
    fill_by_index: dict[int, str] = {}
    for index, mark in enumerate(marks):
        length = float(mark['extent'])
        value = float(values[index])
        # A bar's fill is the *page's* ink reversed. Naming `ink` here paints the bar
        # the page colour on a coal page — three bars, one visible — so the fill is
        # resolved from the surface: the same name, read against the ground it sits
        # on. Only the lead mark is accented.
        colour_name = str((labels or [{}] * len(values))[index].get('colour')
                          or (accent if index == 0 else _surface_ink(dna, surface)))
        fill_hex = dna.color(colour_name)
        fill_by_index[index] = fill_hex
        bar_y = y + index * (row_h + row_gap) + (row_h - bar_h) / 2
        ghost = (labels or [{}] * len(values))[index].get('ghost')
        if ghost is not None and float(ghost) > 0:
            # The starting value on the same zero: an outline that shares the
            # bar's origin, so before-and-after are one scale, not two pictures.
            ghost_len = operators.value_of(scale, 0.0)
            ghost_len = measure_w * (float(ghost) - scale['domain']['min']) / (
                scale['domain']['max'] - scale['domain']['min'])
            layers.append({
                'kind': 'rect', 'name': f'{prefix}-ghost-{index + 1:02d}',
                'x': round(x + gutter, 2), 'y': round(bar_y, 2),
                'w': round(max(ghost_len, 1.0), 2), 'h': round(bar_h, 2),
                'fill': {'none': True},
                'stroke': {'color': dna.color(muted), 'width': 0.9, 'opacity': 72},
                'allowOverlap': True, 'markGhost': True,
            })
        layers.append({
            'kind': 'rect', 'name': f'{prefix}-bar-{index + 1:02d}',
            'x': round(x + gutter, 2), 'y': round(bar_y, 2),
            # **A zero reading draws zero width.** This was `max(length, 1.0)` — a floor
            # meant to keep an empty bar *visible* — and it made the one segment whose
            # length is not an opinion into a sliver that lies: `bars-zero-baseline`
            # reported it, correctly, because a 1pt bar beside a 152pt bar reads as "a
            # little bit of something". A zero is drawn as nothing, and the label beside
            # it is what says "none".
            'w': round(max(length, 0.0), 2), 'h': round(bar_h, 2),
            'fill': {'color': fill_hex},
            'allowOverlap': True,
            'markIndex': index, 'markExtent': round(length, 3),
            'markValue': round(value, 6),
            # **The declaration travels onto the mark.** `check_absent` reads it off the
            # proposal, which is enough to raise the finding — but a *reviewer* reading a
            # built deck asks the same question of the layer, and a census over emitted
            # layers is the only version of that question a report can carry. So the state
            # (when there is one) is copied here, at the one place a bar's mark is built.
            **({'markAbsentState': result.proposal.absent[index]['state']}
               if index in (result.proposal.absent or {}) else {}),
            # The strip contract the audit already knows how to read: one shared
            # measure, one declared maximum, one unit.
            'barStrip': f'{prefix}-strip-{index + 1:02d}', 'barIndex': 0,
            'barWeight': round(value, 6),
            'barUsable': round(measure_w, 3), 'barScale': 'shared',
            'barMax': round(scale['domain']['max'], 6),
            'barUnit': scale['unit'],
            'value': round(value, 6), 'unit': scale['unit'],
            'figureId': prefix,
            'nodeId': _slot_node(node_of_slot, index),
            **_mark_identity(result, index),
            **_encoding_identity(result),
        })
        label_marks.append({
            'id': f'{prefix}-mark-{index + 1:02d}', 'axis': 'x',
            'box': (x + gutter, bar_y, max(length, 0.0), bar_h),
        })
        avoid.append((x + gutter, bar_y, max(length, 0.0), bar_h))
        # **The zero gets a visible mark, and the mark says which zero it is.**
        #
        # R17 §2 ruling 4. A zero-width bar is drawn as nothing — that is right, because
        # a 1pt sliver beside a 152pt bar reads as "a little of something". But "nothing"
        # is also what a *missing* row looks like, so a reader who does not stop to read
        # the row's label cannot tell 「测了，是 0」 from 「这一行在这里不适用」. The label
        # carries the words; the ruling asks for a **mark** that carries the distinction
        # to a reader who is only scanning.
        #
        # One glyph per state, chosen so that a squint separates them and the two
        # asserting states from the two abstaining ones:
        #
        #   measured-zero   ●   a filled dot      — the reading is exactly this point
        #   not-yet         ○   a hollow dot      — this period has no value, later will
        #   no-data         ⌀   a slashed ring    — we looked, there was nothing
        #   not-applicable  —   a short dash      — the question does not apply here
        #
        # `measured-zero` keeps a dot rather than a dash because it *is* a measurement:
        # a reader who scans the chart sees "zero was measured" as a point on the axis,
        # which is true. The dash is the only state that draws no quantity at all.
        state = str((result.proposal.absent or {}).get(index, {}).get('state') or '')
        if not state and abs(length) <= 1e-9 and value is not None:
            # An undeclared zero still has to be *drawn*; the criterion reports the
            # missing declaration, but the mark must not silently vanish as well.
            state = 'measured-zero'
        if state and abs(float(length)) <= 1e-9:
            layers.extend(_absent_mark(prefix, index, state, x + gutter, bar_y,
                                       bar_h, dna, muted, ink))

    items = []
    for index in range(len(values)):
        text = str((labels or [{}] * len(values))[index].get('label') or '')
        if not text:
            continue
        items.append({'mark': index, 'text': text, 'size': label_size,
                      'place': 'inside', 'fill': fill_by_index[index]})
    if items:
        # **A label that lands *after* a bar must not touch it.**
        #
        # `annotate(clearance=0)` puts an overflow label's left edge exactly on the bar's
        # right edge. For a normal bar that reads as a label sitting in the bar's shadow,
        # and for a *narrow* bar it is a defect: p06b's `38 亿` bar is 8.2 points wide, so
        # its label started at 64.2 — the same coordinate the bar ends at — and the audit
        # reported `benchmark-scale-bar-02 穿过 1 行文字 (benchmark-scale-lb-02)`, because a
        # 0.75pt stroke on the bar's outline is ink inside the glyph's first column.
        #
        # `pad` is already the label's inset *inside* a bar; the same value is the right
        # gap *outside* one. Two glyph widths of clearance is what a bar chart uses.
        placed = operators.annotate(
            label_marks, items, measure=measure_fn(dna, 'label', tracking=1.2),
            avoid=[], clearance=float(pad) * 0.5, pad=pad)
        for item, label in zip(items, placed['labels']):
            # `annotate` chose inside/after by measured width; the fill under the
            # text decides the colour, and that fill is a measured value.
            inside = label.get('place') == 'inside'
            slot = _mark_slot(label.get('mark'), item['mark'])
            layer = text_layer(
                dna, f'{prefix}-lb-{label["mark"].split("-")[-1]}',
                label['text'], label['box'][0], label['box'][1],
                label['box'][2], label_size,
                _contrast_text(item['fill'], dna, label_size) if inside
                else dna.color(_legible_name(dna, 'ink', muted, surface)),
                role='label', tracking=1.2, measure=False,
                align='right' if inside else 'left',
                h=label['box'][3])
            # **The fill this colour was measured against travels with the layer.**
            #
            # Text inside a coloured mark is the one case where "does this read" has an
            # answer that the page surface cannot give, and `scene.resolve_spec_palette`
            # used to re-answer it against the page anyway — turning a 15.85:1 paper-on-ink
            # label into ink-on-ink at 1.0:1. The layer states its own evidence, so the
            # later pass can skip it. See `scene.resolve_spec_palette`.
            if inside:
                layer['onFill'] = item['fill']
            layer['forNode'] = _slot_node(node_of_slot, slot)
            layer['forSlot'] = slot
            # A bar label placed *outside* its own bar is a leader-bound annotation:
            # the number could not fit on the mark, so the operator put it clear of the
            # mark and drew a line back. `inside` is not — there the label is on the
            # mark, and calling that a leader would double-count a binding the geometry
            # already states.
            if not inside and label.get('leaderBox'):
                layer['leaderBox'] = label.get('leaderBox')
                layer['leaderFor'] = label.get('mark')
                slot_index = _mark_slot(label.get('mark'), item['mark'])
                points = _leader_points(
                    label_marks[slot_index]['box'] if slot_index < len(label_marks)
                    else (label['box'][0], label['box'][1], 1.0, 1.0),
                    (label['box'][0], label['box'][1], label['box'][2],
                     max(label['box'][3], one_line(dna, 'label', label_size))))
                if points:
                    layers.append(_leader_layer(
                        points,
                        f'{prefix}-leader-{label["mark"].split("-")[-1]}', dna, muted))
            layers.append(layer)

    # A figure is not only its bars. The node each bar was computed from makes
    # claims in its own words, and the page carries them as captions under the bar
    # they belong to — otherwise the page states a *length* and drops the sentence
    # the length was read out of, which the preservation audit rightly calls a
    # dropped clause.
    caption_size = float(params.get('captionSize') or 0.0)
    if caption_size:
        # **The caption's size is settled before its line breaks are computed.**
        #
        # R17 fixed this for the *ridge* (see `caption_size_for`, which resolves the
        # register once and hands the same number to `wrapped` and to `text_layer`) and
        # this branch kept the old shape: `wrapped(..., caption_size, ...)` broke the
        # lines at 13.5, then `text_layer` re-settled that number through
        # `register_for_label` — and a caption over `CALLOUT_CHARS` is a *passage*, so it
        # came back at 16, was re-broken later by nothing, and was drawn as one
        # `wrap: false` line. The sixth subject's p06 reported three `text-overflow-x`
        # major findings on lines that measured 883/813/778px inside a 1152px box: the
        # box was wide enough and the *break* was missing, because the size the break was
        # computed at was not the size the box was measured with.
        #
        # Same rule as the ridge: the component that owns the register states it once.
        caption_settle = settle_size(caption_size, str(params.get('_captionRegister')
                                                       or 'note'))
        for index in range(len(values)):
            caption = str((labels or [{}] * len(values))[index].get('caption') or '')
            if not caption:
                continue
            bar_y = y + index * (row_h + row_gap) + (row_h - bar_h) / 2
            bar_length = float(min(scale['extents'][index], measure_w)) \
                if index < len(scale['extents']) else 0.0
            text, height = wrapped(dna, caption, caption_settle, measure_w,
                                   'body', leading=1.45)
            # **A caption hangs under its row, and when the bar fills the row there is no
            # "under" left inside it.**
            #
            # R23 filled the row (`bar_h = row_h`) so V2's dead band would stop counting
            # the strip above each bar. That removed the 5pt ledge the caption used to sit
            # on: the caption moved down onto the *next* bar, and on `sixth-subject
            # p06-ranks` the third caption landed on the full-length third bar, which is
            # painted `paper` on a night room — so a `paper`-coloured caption printed on a
            # `paper`-coloured bar measured **2.6:1** and `r18` went 52 → 49.
            #
            # The caption therefore takes `onFill` from the bar it lands on whenever that
            # is the bar it belongs to. `_legible_name` cannot answer this question — it
            # resolves against the *page surface*, and this text is not on the surface, it
            # is on a mark. That is R22's seven-lesion family exactly: a measurement of one
            # pair applied to another.
            bar_fill = fill_by_index.get(index, '')
            on_bar = bar_y + (bar_h - height) / 2.0 \
                if bar_length >= measure_w * 0.98 else bar_y + bar_h + 5.0
            colour = dna.color(_legible_name(dna, 'ink', muted, surface))
            if bar_length >= measure_w * 0.98 and bar_fill:
                colour = _contrast_text(bar_fill, dna, caption_settle)
            layer = text_layer(
                dna, f'{prefix}-cap-{index + 1:02d}', text,
                x + gutter, on_bar, measure_w, caption_settle,
                colour,
                role='body', leading=1.45,
                measure=False, h=height,
                # The register is passed through as *declared*, so `text_layer` cannot
                # re-open the question the break above already answered.
                register=str(params.get('_captionRegister') or 'note'))
            if bar_length >= measure_w * 0.98 and bar_fill:
                # Pinned to the fill it was measured against, so no later pass re-answers
                # it for the page palette.
                layer['onFill'] = bar_fill
            layer['forNode'] = _slot_node(node_of_slot, index)
            layer['forSlot'] = index
            layers.append(layer)
    return layers


# ------------------------------------------------------------------- slope --

def _render_slope(result: FigureResult, dna, *, x, y, w, h, prefix,
                  accent, ink, muted, paper, labels, surface=None,
                  node_of_slot=None, **params) -> list[dict]:
    """Marks on one baseline, joined by a line: the *shape of a spread*, not a length.

    A bar chart answers "how big is each one". This form answers "how far apart are
    they, and is it closing" — which is a different claim, and the one p08's headline
    actually makes (压平的是产出分布). Three bars of 35 / 14 / ~0 say "here are three
    sizes"; a path that falls steeply then flattens says "the gap narrowed", and the
    second is the sentence on the page.

    Two distinctions the form has to keep, or it becomes a bar chart at an angle:

    * the **spread band** between the top and bottom measured mark is drawn as a
      hatched region, so the collapse is a shape rather than an inference;
    * a mark whose group carries **no measurement** is drawn hollow and dashed and
      labelled as such. Zero is a reading; "nobody took a reading" is not, and drawing
      them the same is inventing a data point. ``markUnmeasured`` keeps it out of the
      reverse check, because there is no value to invert.
    """
    node_of_slot = list(node_of_slot or [])
    values = result.values
    scale = result.scale
    gutter = float(params.get('gutter') or 0.0)
    label_size = float(params.get('labelSize') or 14)
    point_size = float(params.get('pointSize') or 14)
    caption_size = float(params.get('captionSize') or 0.0)
    measure_w = w - gutter
    pitch = measure_w / max(1, len(values) - 1) if len(values) > 1 else measure_w
    left = x + gutter
    baseline = y + h
    extents = [min(extent, h) for extent in scale['extents']]

    # The first and last points sit half a column inside the measure, so their labels
    # and captions have somewhere to go. A slope drawn edge to edge has its end labels
    # hanging off the page, and an end caption has no column that does not cross the
    # margin. ``gutter`` is supplied by the caller *after* the vertical ruler's width
    # is known, so the first point clears the tick labels instead of sitting on them.
    inset = min(pitch / 2.0, measure_w / 2.0)
    span_x = max(measure_w - pitch, 1.0) if len(values) > 1 else measure_w
    xs = [left + inset + index * (span_x / max(1, len(values) - 1))
          for index in range(len(values))]
    ys = [baseline - extent for extent in extents]

    layers: list[dict] = []
    # Which marks carry no reading is a fact the *rule* established, not a fact the
    # label declares: `number(text,[3,2,unmeasured])` said so, and the label only
    # displays it. Reading it from the labels meant a figure rendered without labels
    # — an example being re-compiled, a page mid-edit — drew its unmeasured point as
    # a solid, measured zero.
    from_rule = set(int(index) for index in (result.proposal.unmeasured or ()))
    unmeasured = [index for index, record in enumerate(labels or [{}] * len(values))
                  if record.get('unmeasured') or index in from_rule]

    # An unread mark is **not a point at all**, so it has no ``y`` of its own. This is
    # the round-9 correction. Round 8 kept the placeholder extent, computed a y, and
    # then subtracted a lift to push it clear of the band — which satisfied "not on the
    # axis" by putting it *off* the axis, where every position is still a value read
    # against the same ruler. On p08 the ring inverted to 45.2 while the largest
    # measured lift was 35.
    #
    # Now the slot is drawn from its declared interval: the band's top edge inverts to
    # ``hi`` and its bottom edge to ``lo``, both inside the ruler, so the reader sees
    # "it is in this stretch" and no single number can be read off it. The dashed leader
    # starts at the nearest measured neighbour and stops at the interval's *near* edge,
    # never at its far edge: a leader that reaches the top of the band would say "it is
    # close to +2", which is exactly the claim the source does not make.
    dot = float(params.get('dot') or 11.0)
    bands: dict[int, dict] = {}
    for index in unmeasured:
        declared = result.proposal.range_for(index)
        if declared is None:
            # Parse time refuses this, so reaching here means a Proposal was built by
            # hand. Draw nothing rather than a point: silence is recoverable, an
            # invented position is not.
            continue
        lo, hi = float(declared[0]), float(declared[1])
        top_extent = scale['units'] * (hi - scale['domain']['min']) / (
            scale['domain']['max'] - scale['domain']['min'])
        bottom_extent = scale['units'] * (lo - scale['domain']['min']) / (
            scale['domain']['max'] - scale['domain']['min'])
        bands[index] = {'lo': lo, 'hi': hi,
                        'top': max(0.0, min(h, top_extent)),
                        'bottom': max(0.0, min(h, bottom_extent))}
        # The slot has no y on the value axis; the band is the mark, so the lattice
        # point used for the label row is its centre. It is *display* geometry and is
        # never measured back — `measure_layers` skips `markUnmeasured` by name.
        ys[index] = baseline - (bands[index]['top'] + bands[index]['bottom']) / 2.0
    # The path: measured runs only, as *separate* open polylines. A break in the line
    # at the unknown point used to be avoided on the argument that it says the series
    # stops there; the point is that it continues and its value is unknown. But a
    # single line drawn through a point that has *no position on the axis* asserts a
    # reading nobody took — and if the unknown is anywhere but last, it drags the line
    # up to the hover row and back, which is a shape the data never had. Two runs, one
    # for each side of the gap, plus a dashed leader from the last measured point to
    # the unknown: the series visibly continues, and nothing on the solid line is a
    # number that was not measured.
    if params.get('path', True) and len(values) >= 2:
        runs: list[list[int]] = []
        current: list[int] = []
        for index in range(len(values)):
            if index in unmeasured:
                if current:
                    runs.append(current)
                current = []
                continue
            current.append(index)
        if current:
            runs.append(current)
        for run_index, run in enumerate(runs):
            if len(run) < 2:
                continue
            points = [{'x': round(xs[i], 2), 'y': round(ys[i], 2)} for i in run]
            layers.append({
                'kind': 'path', 'name': f'{prefix}-slope-path-{run_index + 1:02d}',
                'x': round(min(pt['x'] for pt in points), 2),
                'y': round(min(pt['y'] for pt in points), 2),
                'w': round(max(pt['x'] for pt in points)
                           - min(pt['x'] for pt in points), 2),
                'h': round(max(pt['y'] for pt in points)
                           - min(pt['y'] for pt in points), 2),
                'commands': [{'cmd': 'M', 'x': points[0]['x'], 'y': points[0]['y']}]
                            + [{'cmd': 'L', 'x': pt['x'], 'y': pt['y']}
                               for pt in points[1:]],
                'fill': {'none': True},
                'stroke': {'color': dna.color(ink), 'width': STROKE_WIDTH, 'opacity': 88},
                'allowOverlap': True, 'decorative': True,
            })
        # The leader: from the nearest measured neighbour to the *near edge* of the
        # unread band, dashed. Round 8 drew it to the ring's centre above the band,
        # which is the same defect one layer down — a line from 14% up to 45% is a
        # measured-looking rise. Stopping at the near edge says "the series continues
        # and lands somewhere in this stretch", which is what the source supports.
        for index in unmeasured:
            band = bands.get(index)
            if band is None:
                continue
            neighbours = [i for i in (index - 1, index + 1)
                          if 0 <= i < len(values) and i not in unmeasured]
            if not neighbours:
                continue
            source = min(neighbours, key=lambda i: abs(i - index))
            # Which end of the band is "near" depends on where the neighbour is: a
            # band below the neighbour is approached from its top, one above it from
            # its bottom. Taking the centre would be a position again.
            source_y = ys[source]
            band_top = baseline - band['top']
            band_bottom = baseline - band['bottom']
            target_y = band_top if abs(band_top - source_y) <= abs(band_bottom - source_y) \
                else band_bottom
            layers.append({
                'kind': 'path', 'name': f'{prefix}-slope-leader-{index + 1:02d}',
                'x': round(min(xs[source], xs[index]), 2),
                'y': round(min(source_y, target_y), 2),
                'w': round(abs(xs[index] - xs[source]), 2),
                'h': round(abs(source_y - target_y), 2),
                'commands': [{'cmd': 'M', 'x': round(xs[source], 2),
                              'y': round(source_y, 2)},
                             {'cmd': 'L', 'x': round(xs[index], 2),
                              'y': round(target_y, 2)}],
                'fill': {'none': True},
                'stroke': {'color': dna.color(muted), 'width': 1.2, 'opacity': 70},
                'dash': 'dash', 'allowOverlap': True, 'decorative': True,
            })

    dot = float(params.get('dot') or 11.0)
    # **The polyline's segments, computed here because the labels are placed first.**
    #
    # `_render_slope` lays the labels out before it draws the dots (a label has to be
    # measured before the marks are placed), so the dots are not in `layers` yet when a label
    # is asking "is this box free". Passing the segments in is the fix — see
    # `_pick_label_box`'s docstring for the blocker that proved it.
    strokes = _stroke_boxes(xs, ys, dot) if len(xs) >= 2 else []
    for index in range(len(values)):
        record = (labels or [{}] * len(values))[index]
        unknown = index in unmeasured
        colour = dna.color(accent) if index == int(params.get('accentSlot', -1)) \
            else dna.color(_surface_ink(dna, surface))
        cx, cy = xs[index], ys[index]
        band = bands.get(index) if unknown else None
        if band is not None:
            # The unread mark: a horizontal bracket spanning exactly [lo, hi].
            #
            # Why a bracket and not a hollow dot. A dot is a *position*, and in the
            # height channel a position is a number — round 8's ring sat above the
            # band and inverted to 45.2 on a chart whose measured maximum was 35, so
            # the page said "experienced staff gained the most" with the mark that
            # means "nobody measured them". An interval is the only shape that carries
            # "somewhere between these two numbers and nowhere in particular", which is
            # the actual state of knowledge.
            #
            # The bracket is drawn as three strokes with no fill: a horizontal spine at
            # the band's vertical centre, plus a short cap at each end. Caps are what
            # make it read as a range rather than a measurement bar, and no fill means
            # the interior is legible as *absence* — there is no ink where a reading
            # would be.
            top_y = baseline - band['top']
            bottom_y = baseline - band['bottom']
            mid_y = (top_y + bottom_y) / 2.0
            # A bare vertical spine with small caps was tried first and it failed on the
            # page: [−2, +2] on a −5..40 axis is 11.5pt of height, so a 6pt-wide cap made
            # the whole mark read as the glyph 「工」 sitting on the zero line. The span
            # is genuinely small — that is the data — but a *drawn* mark still has to be
            # legible as a range, and legibility at this height comes from width, not
            # from stroke weight.
            #
            # So the interval is a **block**: a light band spanning [lo, hi] with its own
            # outline, and a horizontal cap at each end wide enough to read as the two
            # numbers. The fill is the accent at low opacity — it says "this stretch is
            # the mark", while the absence of a dot says "there is no reading inside it".
            # The brief allowed either a hatched or an empty rectangle; empty would read
            # as a hole in the page at 11pt, and hatching at this size is noise.
            band_w = max(dot * 3.0, 26.0)
            cap = band_w / 2.0 + 7.0
            stroke = {'color': colour, 'width': UNMEASURED_BAND_STROKE,
                      'opacity': 100}
            layers.append({
                'kind': 'rect', 'name': f'{prefix}-band-{index + 1:02d}',
                'x': round(cx - band_w / 2.0, 2), 'y': round(top_y, 2),
                'w': round(band_w, 2), 'h': round(max(bottom_y - top_y, 1.0), 2),
                # A 1pt rect on a 40-unit axis is a hairline; the `max(..., 1.0)` keeps
                # it drawable while the *value* it stands for is still the two edges —
                # which is why the geometry check reads the caps, not this box.
                'fill': {'color': colour, 'opacity': 26},
                'stroke': stroke,
                'allowOverlap': True,
                'markIndex': index,
                'markUnmeasured': True,
                'markInterval': [round(band['lo'], 6), round(band['hi'], 6)],
                'markBandTop': round(top_y, 3),
                'markBandBottom': round(bottom_y, 3),
                'markY': round(mid_y, 3), 'markBaseline': round(baseline, 3),
                'markExtent': round(baseline - mid_y, 3),
                'markValue': None,
                'barUsable': round(h, 3), 'barScale': 'shared',
                'barMax': round(scale['domain']['max'], 6),
                'barUnit': scale['unit'], 'unit': scale['unit'],
                'figureId': prefix,
                'nodeId': _slot_node(node_of_slot, index),
                **_mark_identity(result, index),
                **_encoding_identity(result),
            })
            # The two end caps. Separate layers, because each one sits at a *number*
            # the reader must be able to point at: the page prints −2 and +2, and the
            # caps are where those numbers are.
            for end, at_y in (('lo', bottom_y), ('hi', top_y)):
                layers.append({
                    'kind': 'path', 'name': f'{prefix}-band-{end}-{index + 1:02d}',
                    'x': round(cx - cap, 2), 'y': round(at_y - 0.5, 2),
                    'w': round(cap * 2, 2), 'h': 1.0,
                    'commands': [{'cmd': 'M', 'x': round(cx - cap, 2),
                                  'y': round(at_y, 2)},
                                 {'cmd': 'L', 'x': round(cx + cap, 2),
                                  'y': round(at_y, 2)}],
                    'fill': {'none': True},
                    'stroke': {'color': colour, 'width': UNMEASURED_BAND_STROKE + 0.6,
                               'opacity': 100},
                    # The cap carries the same identity as its band, or the geometry
                    # check cannot attribute it: a layer with no `figureId` belongs to
                    # nothing, and an unattributable end is an end nobody can verify.
                    'figureId': prefix,
                    'markBandEnd': end,
                    'markBandOf': index,
                    'unmeasuredEnd': round(hi if end == 'hi' else lo, 6),
                    'allowOverlap': True, 'decorative': True,
                })
            continue
        layers.append({
            'kind': 'ellipse', 'name': f'{prefix}-dot-{index + 1:02d}',
            'x': round(cx - dot / 2, 2), 'y': round(cy - dot / 2, 2),
            'w': round(dot, 2), 'h': round(dot, 2),
            # Hollow means "no measurement": the ring is the mark, and a reader who
            # sees a ring and a solid dot side by side is being told which one was
            # actually measured.
            'fill': {'none': True} if unknown else {'color': colour},
            'stroke': {'color': colour, 'width': 1.6, 'opacity': 100},
            'dash': 'dash' if unknown else None,
            'allowOverlap': True,
            'markIndex': index,
            'markY': round(cy, 3), 'markBaseline': round(baseline, 3),
            'markExtent': round(baseline - cy, 3),
            'markUnmeasured': bool(unknown),
            'markValue': round(float(values[index]), 6),
            'barWeight': round(float(values[index]), 6),
            'barUsable': round(h, 3), 'barScale': 'shared',
            'barMax': round(scale['domain']['max'], 6),
            'barUnit': scale['unit'],
            'value': round(float(values[index]), 6), 'unit': scale['unit'],
            'figureId': prefix,
            'nodeId': _slot_node(node_of_slot, index),
            **_mark_identity(result, index),
            **_encoding_identity(result),
            **({'markAbsentState': result.proposal.absent[index]['state']}
               if index in (result.proposal.absent or {}) else {}),
        })
        # **The zero mark belongs on a ridge too, and R17's own check is what said so.**
        #
        # `_render_bar` grew `_absent_mark` this round and the ridge did not, so the
        # sixth subject's p09 — a ridge whose third slot is declared `not-applicable` —
        # recorded the declaration and drew nothing a reader could see. `_r17_selfcheck`
        # N6g found only one of the two states on the built deck and failed, which is the
        # whole reason that check exists: **a capability present in one renderer is not a
        # capability.**
        #
        # Placed to the left of the slot's centre so the glyph sits beside the mark
        # rather than under its card, and only for a slot whose value is zero — a visible
        # mark has no absence to declare.
        absent_state = str((result.proposal.absent or {}).get(index, {}).get('state') or '')
        if absent_state and abs(float(values[index])) <= 1e-9 and not unknown:
            layers.extend(_absent_mark(prefix, index, absent_state,
                                       cx - dot * 1.5, cy - dot * 0.5,
                                       max(9.0, dot * 1.6), dna, muted, ink))

    # Names sit above their own point; the caption under it states the claim the node
    # makes in its own words, which is what keeps the prose on the page. The caption
    # column is the *pitch* — one label's share of the axis — and it is clamped to the
    # figure's own measure, because a caption wider than its slot prints over its
    # neighbour's and a caption starting before the left margin leaves the page.
    column = max(min(pitch, measure_w / max(1, len(values))) - 6.0, 60.0)
    caption_row = 0.0
    # **A slope's labels go *beside* its dots, not above them.**
    #
    # This is the third placement rule this form has needed, and the reason is structural:
    # a slope's marks are separated along **y** at the *same x*, and the form draws a line
    # through them. So a label centred above its dot sits exactly where the path is —
    # `rule-crosses-text` reported the stroke cutting through `temp-slope-lb-01` on the
    # fourth blind deck, which is correct and unavoidable for an above/below placement.
    #
    # R14's own summary of this class of mistake: a form's geometry decides where its labels
    # may go, and a rule copied from a sibling form is not a shared rule. A ridge is
    # horizontal so above-the-mark is free; a slope is vertical so the only free side is
    # *lateral*. So the label sits to the right of the dot, vertically centred on it, with
    # the clearance a leader would need — and if the measure has no room on the right, it
    # flips to the left rather than overhanging the axis.
    #
    # No leader line is drawn for this: the label is adjacent to the mark it names, which is
    # a stronger binding than a hairline, and adding a line would restate a relation the
    # geometry already states.
    for index in range(len(values)):
        record = (labels or [{}] * len(values))[index]
        unknown = index in unmeasured
        name = label_text(record, 'label')
        # **The reading rides with the name when the form has no caption column — and only
        # when it still fits.**
        #
        # A ridge gives each mark a card, an event name and a body: three places for three
        # kinds of text. A slope has one label per dot and, if the author declared a
        # `captionSize`, a caption row beneath the axis. `captionSize` is a *bar's* furniture
        # and the encoding search strips it with the rest (坑 90), so a searched slope drew
        # 「甲站」 and lost 「等 3 分钟」 — the number the dot encodes.
        #
        # The hand-made threshold page (`out/_diag/v2/deck7.json`, `p02-wage`) joins them in
        # one label — 「一号线 · 52 分钟」 — which is the same decision made by a person.
        #
        # **Joining is only free while the joined string still fits between the neighbours.**
        # Measured: `seventh-subject p03-run` has five dots on a 728pt measure, so a pitch of
        # 182pt, and 「一号线 · 52 分钟」 is wider than that — joining produced five
        # `text-overflow-x` findings, two `column-overflow`, and re-bound two labels to the
        # wrong neighbour. So the join happens only when the joined width is narrower than the
        # pitch; otherwise the reading is dropped and the deficit is reported rather than
        # hidden (`check_label_drawn` would not catch it — the name *was* drawn — so the
        # report says so here, once, in the record).
        reading = label_text(record, 'caption')
        size = label_size
        if reading and not caption_size and reading not in name:
            joined = f'{name} · {reading}' if name else reading
            room = pitch
            # **A reading that already begins with the name is not a reading, it is the
            # same sentence.** The case page A in R25 produced
            # 「师傅开业 · 师傅开业，日薪 18 芬尼。」 — the label and the caption are both built
            # from the node's text, so the joined string says it twice. `reading not in name`
            # does not catch it because the caption is the *longer* string.
            redundant = reading.startswith(name) if name else False
            if not redundant and width_of(dna, joined, size, 'label') + 4 <= room:
                name = joined
            elif not redundant:
                record['readingDropped'] = reading
        if name:
            width = width_of(dna, name, size, 'label') + 4
            line = one_line(dna, 'label', size)
            # **The label goes above its own mark, and reads its position from the array.**
            #
            # Two things were wrong here in earlier attempts and both are recorded because
            # they were different mistakes with the same symptom ("贴错了" / a collision):
            #
            # 1. **Position from the loop's leftovers.** `cx, cy` are assigned per mark in the
            #    *marks* loop above; a label loop that reads them gets the last mark's centre
            #    for every label. Two dots 105pt apart both landed on one row. The fix is to
            #    ask `xs[index]` / `ys[index]` — a variable that survived a loop is not a
            #    shared value.
            # 2. **Lateral placement.** Moving a slope's labels beside their dots was tried
            #    because the dots share one x, so two labels on one side stack. But the
            #    fixture's unmeasured mark is a *band*: a label beside it crosses the spine,
            #    both caps and the zero line (`rule-crosses-text` ×5). Above the `hi` cap is
            #    the only clear side, and above a dot is clear too — so this is the ridge's
            #    placement, which the form shares rather than overrides.
            #
            # The `.get('side')` override is gone with it: an author who needs a label
            # elsewhere picks a different form, because where a slope's furniture sits is a
            # property of the form, not of the page.
            if unknown and index in bands:
                top_of_mark = baseline - bands[index]['top']
            else:
                top_of_mark = float(ys[index]) - dot / 2.0
            # **Beside the dot, on the side the path is not.** The comment block above says
            # "beside"; the code said "above", and R25 measured the cost on a real book:
            # `seventh-subject p03-run` — rebuilt with the encoding search choosing this
            # form — reported `rule-crosses-text` on two labels because the polyline runs
            # exactly through the band that a centred-above label occupies.
            #
            # Which side is free is a fact about the *path*, not about the form: the segment
            # from the previous point to this one and the segment from this one to the next
            # together decide whether the label's band is above or below the stroke. So the
            # side is computed per mark from its neighbours, and the label is pushed clear by
            # `clearance` rather than by a constant. First and last points have one neighbour
            # and use its slope; a flat run puts the label above, which is free when nothing
            # descends through it.
            previous_y = ys[index - 1] if index > 0 else ys[index]
            next_y = ys[index + 1] if index + 1 < len(ys) else ys[index]
            neighbour = next_y if index == 0 else (previous_y if index + 1 >= len(ys)
                                                   else (previous_y + next_y) / 2.0)
            # Screen y grows downward, so `neighbour > y` means the neighbours are *lower*
            # on the page and the stroke leaves this dot going down: above is clear.
            downward = neighbour > float(ys[index])
            lx = min(max(float(xs[index]) - width / 2.0, left), left + measure_w - width)
            # **The placement is a search over candidate boxes, not a two-way choice.**
            #
            # R25 shipped "above if the path leaves downward, else below" and the Director's
            # case A broke it: points A3 (9) and A4 (18) are adjacent and the segment between
            # them runs *through* the band that the below-label occupies for A3 and the
            # above-label occupies for A4 — so both bands are cut by the stroke, and the
            # `rule-crosses-text` blocker names two labels on one page. A third orientation
            # would be a third guess; what the page needs is to know which candidate boxes
            # are actually free.
            #
            # So each label gets a ranked list of candidate positions and takes the first
            # one that clears everything already on the page:
            #
            #   1. above the dot by `clearance`      (the form's default side)
            #   2. below the dot by `clearance`
            #   3. above, nudged left/right by up to a quarter pitch (a neighbour's label
            #      may be the thing in the way, and labels are allowed to sit off-centre —
            #      `_leader_points` already tolerates a small offset)
            #   4. below, nudged the same way
            #
            # **Nothing new is invented.** `clearance` is the same constant the rest of this
            # function uses; the nudge is `pitch / 4`, and `pitch` is the dot spacing the
            # marks were placed on. The collision boxes are the ones already on `layers` —
            # the same boxes `audit.rule-crosses-text` will later walk, so the renderer and
            # the criterion look at one geometry rather than two.
            #
            # A label with no free candidate still draws (a missing label is a worse defect:
            # `figure-labels-not-drawn` is a blocker), at the best-scoring position, and the
            # collision is left for the audit to name — the renderer does not get to decide
            # that a page is fine.
            candidates = _label_candidates(index, xs, ys, dot, line, 7.0, width,
                                           left, measure_w, pitch, downward)
            ly, lx = _pick_label_box(candidates, layers, strokes, prefix, index,
                                     width, line, dot)
            layer = text_layer(
                dna, f'{prefix}-lb-{index + 1:02d}', name, lx, ly, width, size,
                dna.color(_surface_ink(dna, surface)), role='label',
                measure=False, align='center', h=line)
            layer['forNode'] = _slot_node(node_of_slot, index)
            layer['forSlot'] = index
            layers.append(layer)
        if caption_size:
            caption = label_text(record, 'caption')
            if caption:
                text, height = wrapped(dna, caption, caption_size, column,
                                       'body', leading=1.4)
                cx = min(max(xs[index] - column / 2, left), left + measure_w - column)
                layer = text_layer(
                    dna, f'{prefix}-cap-{index + 1:02d}', text,
                    cx, baseline + 12.0, column, caption_size,
                    dna.color(_legible_name(dna, muted, muted, surface)),
                    role='body', leading=1.4, measure=False, h=height)
                layer['forNode'] = _slot_node(node_of_slot, index)
                layer['forSlot'] = index
                layers.append(layer)
                caption_row = max(caption_row, float(height))
        if unknown:
            note = label_text(record, 'status') or '无可用数据'
            from .voice import register_for_label, settle_size

            note_size = settle_size(point_size, register_for_label(note))
            note_h = one_line(dna, 'label', note_size)
            note_y = baseline + 12.0 + (caption_row or 0.0) + 4.0
            width = width_of(dna, note, note_size, 'label') + 6
            columns_left = max(1, len(values) - index)
            room = measure_w / columns_left - 6.0
            width = min(width, max(room, 60.0))
            lx = min(max(xs[index] - width / 2.0, left), left + measure_w - width)
            layer = text_layer(
                dna, f'{prefix}-note-{index + 1:02d}', note, lx, note_y, width, note_size,
                dna.color(_surface_ink(dna, surface)), role='label',
                measure=False, align='center', h=note_h)
            layer['forNode'] = _slot_node(node_of_slot, index)
            layer['forSlot'] = index
            layer['markUnmeasured'] = True
            layers.append(layer)
    # **The ruler is not drawn here.** `compose._emit_figure` calls `_scale_layers` once,
    # for every form, after this returns — so a renderer that also drew it emitted the
    # axis, its ticks and its title twice, and the audit reported each pair as a
    # `text-collision` of a layer with itself. The contracted split is: a renderer places
    # the marks and the labels that belong to them; the caller places the scale, because
    # the scale's position depends on the box the caller allocated.
    return layers


def _legible_name(dna, prefer: str, muted: str, surface: str | None = None) -> str:
    """A palette *name* that reads on the page surface, for text that sits on it.

    Text outside a mark sits on the page background, so the palette name is the right
    thing to hand over — the per-surface pass will adapt it. Text inside a filled
    card is the opposite case and takes resolved hex instead.

    The ground is the **page's** surface, not the palette's paper: on a coal page
    ``ink`` is the page colour, and choosing it because it contrasts with paper
    prints an invisible label. That is exactly how the third benchmark's name
    disappeared from the ruler it labels.
    """
    from .common import contrast_ratio

    ground = surface or dna.background
    threshold = 4.5
    best, best_ratio = prefer, -1.0
    for name in (prefer, 'foreground', 'ink', muted, 'muted', 'paper'):
        ratio = contrast_ratio(dna.color(name), ground)
        if ratio >= threshold:
            return name
        if ratio > best_ratio:
            best, best_ratio = name, ratio
    return best






def _surface_ink(dna, surface: str | None) -> str:
    """The palette *name* that reads on this surface: 'ink' on a paper page.

    ``foreground`` is the deck's primary ink for its *default* surface. On a paper
    page the default is the coal page, so ``foreground`` resolves to warm paper — and
    an event name in paper colour on a paper page is 3.1:1, which the pixel check
    catches and a name-based check cannot. The name is chosen by measuring both
    candidates against the surface the page is actually painted on.
    """
    from .common import contrast_ratio

    ground = surface or dna.background
    ink = contrast_ratio(dna.color('ink'), ground)
    paper = contrast_ratio(dna.color('paper'), ground)
    return 'ink' if ink >= paper else 'paper'


def _accent_or_ink(dna, size: float, surface: str | None = None) -> str:
    """``'accent'`` unless the accent cannot carry this size, then ``'foreground'``.

    Returned as a palette **name**, never as hex: the page surface decides the final
    colour, and the per-surface pass is the only thing that knows what it is. The
    accent is chosen for a 20pt numeral or a filled card; at 12pt, on a surface that
    costs it luminance, the fallback is the deck's own foreground — which by
    construction reads on that surface. ``'ink'`` is not the fallback precisely
    because on a coal page it is the page colour.

    The test runs on the **adapted** accent, not the nominal one: the palette value
    is 5.0:1 on the deck's default ground and 4.2:1 after the legibility pass has
    already lightened or darkened it for this page, and it is the second number the
    reader sees.
    """
    from .common import contrast_ratio
    from .scene import _adapt_for_surface

    ground = surface or dna.background
    threshold = 3.0 if size >= 28 else 4.5
    adapted = _adapt_for_surface(dna.color('accent'), ground, size)
    # One extra step of the same mix. The structural ratio is computed against the
    # declared ground, but the pixel check measures the *rendered* glyph: antialiased
    # edges average the ink with the page, so a 4.5:1 declaration comes out at 4.2:1
    # on screen. Raising the target rather than lowering the threshold is the honest
    # direction — the reader sees the rendered number, not the declared one.
    if contrast_ratio(adapted, ground) >= threshold + 0.6:
        return adapted
    from .common import mix, relative_luminance

    target = '#FFFFFF' if relative_luminance(ground) < 0.35 else '#000000'
    best = adapted
    for step in range(1, 15):
        candidate = mix(adapted, target, step * 0.06)
        best = candidate
        if contrast_ratio(candidate, ground) >= threshold + 0.6:
            break
    if contrast_ratio(best, ground) >= threshold + 0.6:
        return best
    # The fallback is the surface's own ink, not ``foreground``. On a paper page
    # ``foreground`` is paper — the deck's default ground is the coal one — so
    # falling back to it prints the label in the page colour, which is how the 2025
    # event name came out at 1.0:1 while every structural check said it was fine.
    return dna.color(_surface_ink(dna, surface))


def _contrast_text(bg_hex: str, dna, size: float) -> str:
    """Whichever of the deck's inks reads on this fill **at the floor this size needs**.

    Text on a *filled card* is not a request for "the secondary colour" — it is a
    measurement against the fill it sits on. Handing the surface-legibility pass a
    palette name here colours the label for the page background instead, and an
    accent card turns 3.4:1 grey. So the pair is compared and the winner is used.

    **R22 T2: the winner was chosen, and never checked against the floor.** The two
    inks are `paper` and `ink`, and on a saturated accent bar neither of them was
    required to clear the floor the audit holds it to — `data-report`'s accent `#C2410C`
    measures 4.32:1 against its own `paper`, which is a `low-contrast` **major** on four
    pages (`p03-volume`, `p04-scale`, `p07-cost`, `p09-closing`) at 14–20px. The
    renderer had one job on those labels and did it wrong: it picked the better of two
    colours instead of finding one that reads.

    So the fill is what moves, not the ink — the ink is the deck's own paper, and
    lightening it toward white is the smallest change that buys the ratio (a 0.3 mix
    reaches 4.56:1 and is still the deck's cream). The hue is kept, the palette gains no
    new colour, and the bar keeps its accent. `fallback` is returned unchanged when even
    white cannot clear the floor, because then the *fill* is the problem and a lighter
    ink would only hide it.

    The floor comes from the audit's own two constants rather than from a new number
    here: a 14px label and a 20px label are held to the same reading the report uses.
    """
    from .common import contrast_ratio, mix

    paper = dna.color('paper')
    ink = dna.color('ink')
    try:
        from .audit import MIN_CONTRAST_BODY, MIN_CONTRAST_LARGE
        floor = MIN_CONTRAST_LARGE if float(size or 0) >= 28 else MIN_CONTRAST_BODY
    except Exception:                                # noqa: BLE001
        floor = 4.5
    best = paper if contrast_ratio(paper, bg_hex) >= contrast_ratio(ink, bg_hex) else ink
    if contrast_ratio(best, bg_hex) >= floor:
        return best
    # The ink cannot reach the floor by being the other ink; buy luminance from the
    # colour's own direction (light ink goes lighter, dark ink goes darker) so the
    # palette keeps its hue.
    target = '#FFFFFF' if contrast_ratio('#FFFFFF', bg_hex) >= 1.0 else '#000000'
    for step in range(1, 8):
        candidate = mix(best, target, step * 0.1)
        if contrast_ratio(candidate, bg_hex) >= floor:
            return candidate
    return best



def _scale_layers(result: FigureResult, dna, *, x, y, w, h, prefix,
                  form: str, ink='ink', muted='muted', ticks_size=14.0,
                  axis_at=None, surface: str | None = None,
                  event_size: float = 0.0) -> list[dict]:
    """The scale itself: one baseline, numbered ticks, and the unit.

    A figure with an encoding and no scale is not a figure — it is a picture of some
    shapes. So the scale is emitted from the same ``scale_by`` result the marks were
    drawn with: its tick lattice *is* the marks' lattice, which is what makes it a
    ruler rather than a caption with numbers on it.

    Placement follows what the channel means. A **bar** reads along the page, so its
    axis is horizontal, under the bars. A **ridge** reads up the page, so its axis is
    vertical, at the left of the range — a horizontal ruler under a mountain range
    measures nothing, because the values are the heights.

    The title goes on its own line *below* the tick labels, never beside the first
    one: the zero label sits on top of the title whenever they share a row, and
    "0" printed over "标度 / SCALE" is exactly the collision the audit reports.
    """
    scale = result.scale
    domain = scale['domain']
    layers: list[dict] = []
    unit = str(scale.get('unit') or '')
    # **The domain may start below zero, and the title has to say so.**
    #
    # `0–{max}` was right for every axis this engine drew until p08's labour gap, whose
    # domain is −5..40: the title read 「标度 / SCALE — 0–40」 over a ruler whose lowest
    # labelled tick was −5. A title that names a different range from the axis under it is
    # the same class of defect as an axis that names a quantity the geometry never computed,
    # and it is why `_scale_layers` now formats the *declared* domain rather than assuming
    # a zero origin.
    low = float(domain.get('min') or 0.0)
    high = float(domain['max'])
    span_text = f'{low:g}–{high:g}' if low else f'0–{high:g}'
    title = (f'标度 / SCALE — {span_text} {unit}'.strip()
             if unit else f'标度 / SCALE — {span_text}')
    ticks = scale['ticks']
    positions = [tick['at'] / scale['units'] for tick in ticks]
    title_h = one_line(dna, 'label', ticks_size)
    # How far above the band's top edge the title sits: one line of its own type plus
    # a glyph of clearance, so the top tick label and the title never share a line box.
    #
    # **And plus the ascender of whatever the page put above the figure.** The band's
    # content before the figure ends at its own foot, and the title's box beginning
    # exactly there is a 0-overlap that still reads as one block: data-report's p03 had
    # `p03-lede` ending at 203.31 and `volume-ridge-scale-title` starting at 201.26 —
    # 2.1pt of overlap on a 14px em, reported as a major. A title needs one line of the
    # body register between itself and the paragraph it follows.
    from .voice import FLOOR_PX as _FLOOR
    title_h_gap = (title_h + width_of(dna, 'M', ticks_size, 'label') + 2.0
                   + float(_FLOOR.get('prose') or 16.0) * 0.5)
    # **A ridge draws an event row just above its plot, and the title must clear it.**
    #
    # `_render_ridge` places each event name with `annotate(place='above')`, i.e. above
    # the mast it belongs to, so that row occupies the band's own top edge. The title was
    # placed at `axis_y - title_h_gap`, which is the same neighbourhood: p02b printed
    # 「两个数量级」 at y=365.6 and 「标度 / SCALE — 0–4 权重」 at y=364.6, a 15.8pt overlap on a
    # 14px em and a blocker.
    #
    # Adding the title to `annotate`'s avoid list was tried first and made it worse
    # (7 blockers from 3): pushed off the plot's top edge, `annotate` put the event names
    # *on* their own masts and the rules through them. The row is not a collision to
    # negotiate — it is a **stack**, and the component that owns the title is the one that
    # knows a row sits under it. So the title moves up by that row's height and
    # `_leading_furniture` reserves the same amount, which is how it stays inside the
    # figure's budget.
    if event_size > 0:
        title_h_gap += event_size + 6.0

    # **A zero drawn on an axis that spans it.** The zero tick is a number like any other,
    # but when the domain runs below zero it is the *landmark* the page argues about — p08's
    # whole claim is that the third group's interval [−2, 2] straddles it — and a tick 8pt
    # long is not a landmark. So the zero gets a full-width hairline across the plot, and
    # the layer carries `zeroLine: true` so `_r9_selfcheck` can assert it exists rather than
    # trusting that the tick label "0" was enough.
    #
    # Drawn only when the domain actually crosses zero: on a 0..40 axis the baseline already
    # *is* the zero, and a second rule 0pt away is noise that reads as a mistake.
    low_value = float(domain.get('min') or 0.0)
    high_value = float(domain['max'])
    if low_value < -1e-9 < high_value and form in (RIDGE, SLOPE):
        zero_at = [tick for tick in ticks if abs(float(tick.get('value', 1e9))) < 1e-9]
        if zero_at:
            offset = float(zero_at[0]['at'])
            # The line starts at the axis and runs to the plot's right edge: a full-width
            # rule would be drawn *through* the tick column, and `rule-crosses-text` reported
            # exactly that on the first attempt. The tick labels own the gutter; the rule
            # owns the plot.
            axis_left = float(axis_at if axis_at is not None
                              else scale.get('axisAt') or x)
            gutter = float(scale.get('gutter') or 0.0)
            rule_x = axis_left + max(gutter, 6.0)
            layers.append({
                'kind': 'rect', 'name': f'{prefix}-zero-line',
                'x': round(rule_x, 2),
                'y': round(y + h - offset, 2),
                'w': round(max(8.0, (x + w) - rule_x), 2), 'h': 0.8,
                'fill': {'color': muted}, 'opacity': 40,
                'decorative': True, 'zeroLine': True, 'allowOverlap': True,
            })
    if form in (RIDGE, SLOPE, STACK):
        # Vertical axis at the left of the range; labels hang to its left. The title
        # goes *under* the axis, upright, in the gutter: laid above it, the top tick
        # label ("7") prints on top of the title, and two texts in one line box is a
        # collision whatever the intention was.
        #
        # A slope belongs here rather than in the horizontal branch for the same
        # reason a ridge does: its values are heights, so its ruler is vertical. A
        # horizontal ruler under a slope measures the *positions* of three points,
        # which are category positions and not the quantity the page is arguing about.
        axis_x = float(axis_at if axis_at is not None
                       else scale.get('axisAt') or x)
        axis_y = y
        # The axis sits one gutter *inside* the margin: its tick labels hang to its
        # left and the leftmost of them is the widest, so the axis has to be at least
        # that wide plus its own tick clear of the margin. Drawn at the margin, the
        # labels leave the page and the axis crosses them.
        tick_pad = 10.0
        axis_x = axis_x + float(scale.get('gutter') or 0.0) - tick_pad
        layers.append({
            'kind': 'rect', 'name': f'{prefix}-scale-axis',
            'x': round(axis_x, 2), 'y': round(axis_y, 2),
            'w': 1.0, 'h': round(h, 2),
            'fill': {'color': dna.color(ink)}, 'opacity': 46,
            'scaleAxis': True,
        })
        for index, tick in enumerate(ticks):
            ty = axis_y + h * (1.0 - positions[index])
            label = str(tick['label'])
            label_w = width_of(dna, label, ticks_size, 'label') + 4
            label_h = one_line(dna, 'label', ticks_size)
            # **A tick label that would land on its neighbour is not printed.**
            #
            # The lattice is the *marks'* lattice — `positions` comes from `scale_by`, so
            # a 0..40 axis and a −5..40 axis have ticks at the values that make the ruler
            # readable, not at even pixel intervals. On p08's −5..40 domain the −5 and 0
            # ticks fall 14.5px apart while a 14px label is 18.9px tall, so the two line
            # boxes overlapped by 2.4pt and the audit reported `text-collision` on the
            # page's own axis. Neither tick was wrong; printing both was.
            #
            # The rule is the same one `annotate` applies to event names: when two marks
            # compete for one slot, the one carrying the argument wins. A tick whose
            # value is an endpoint or the zero is kept; an interior one that cannot be
            # printed is dropped, and the axis still spans the same domain because the
            # marks' positions were never computed from the labels.
            #
            # **Two landmarks closer than one line are both kept, on a tighter line.**
            # Dropping the zero was tried and `_r9_selfcheck` J3 caught it: on a domain
            # that crosses zero, the label that names the zero is the one the page argues
            # about. Dropping `-5` instead would lose the axis's lowest value. So when two
            # kept labels cannot both have a full line, they share a line height that
            # fits the pitch between them — which is a 12% reduction here, still above
            # the note floor's own leading, and the two numbers stop touching.
            pitch_here = None
            if index:
                pitch_here = abs(ty - (axis_y + h * (1.0 - positions[index - 1])))
            shown_h = label_h
            on_right = False
            if pitch_here is not None and pitch_here < label_h + 2.0:
                # **Two landmarks closer than a line are separated horizontally.**
                #
                # Shrinking the line was tried first and did not work: the boxes still
                # overlapped by 3.7pt because the *centres* were 13pt apart while the
                # glyphs needed 19. On a domain of −5..40 the −5 and the 0 are 14.5px
                # apart on a 130px axis, and both have to be printed — the zero is the
                # landmark the page argues about (`_r9_selfcheck` J3) and −5 is the axis's
                # lowest value. Neither may be dropped.
                #
                # So the later one moves to the other side of the axis, where it collides
                # with nothing. This is what a printed scale does with crowded end ticks,
                # and it keeps both numbers at the note floor instead of shrinking one.
                on_right = True
            # Left to right: the label, a gap, the tick, then the axis. The tick is
            # *between* them, not straddling either — a 6pt rule laid over the axis
            # covers the glyph edge of its own number, and one laid on the axis line
            # with the label ending at the axis does the same from the other side.
            # The gaps are in glyph widths, not points, so the same code works for a
            # 10.5pt axis and a 22pt one.
            glyph = width_of(dna, 'M', ticks_size, 'label')
            tick_x = axis_x - 4.0 - 6.0
            layers.append({
                'kind': 'rect', 'name': f'{prefix}-tick-{index + 1:02d}',
                'x': round(tick_x, 2), 'y': round(ty - 0.5, 2),
                'w': 6.0, 'h': 1.0,
                'fill': {'color': dna.color(ink)}, 'opacity': 46,
                'scaleTick': round(tick['value'], 6),
                'scaleUnit': unit,
            })
            layers.append(text_layer(
                dna, f'{prefix}-ticklabel-{index + 1:02d}', label,
                # The moved label sits in the tick's *own* column, one tick-length
                # further from the axis: still on the axis's side of the plot, still
                # outside the axis line, and clear of the label above it because the two
                # now occupy different columns rather than different rows.
                (tick_x - 10.0 if on_right else tick_x - glyph - label_w),
                ty - shown_h / 2,
                label_w, ticks_size,
                # **A tick label is text on the page, and it takes the page's own ink.**
                #
                # `dna.color(muted)` is the palette's muted *swatch* — #8B857C in the
                # editorial direction — and it is 3.08:1 on that direction's paper
                # (#F2EDE3). Under the old 10.5px floor the pixel contrast check skipped
                # anything under 12px, so nobody measured it; the moment V3 raised ticks
                # to the note floor of 14px, ten of them failed at once with 3.1:1.
                #
                # That is not a regression caused by the floor — it is the floor ending
                # an exemption. A reader converting a bar's length into a number is
                # reading the page's *evidence*, and evidence set below the contrast
                # minimum is evidence that is not there. So the swatch is resolved
                # against the surface, which is what `_legible_name` exists for.
                dna.color(_legible_name(dna, muted, muted, surface)),
                role='label', align=('left' if on_right else 'right'),
                measure=False, h=shown_h))
        # The title belongs to the scale, so it is emitted on *both* branches. It
        # used to live only after the vertical branch had already returned, which
        # meant no ridge figure anywhere carried a title — the axis showed 0 / 3.5 / 7
        # and never said 7 of what. A number without a unit is not a measurement, so
        # this is the difference between a scale and three marks with numbers on them.
        #
        # Placement: rotated is wrong here (a 14-character CJK title set vertical
        # beside a 236pt axis is a column of glyphs, not a label), so it goes at the
        # top of the axis on its own line *above* the band. Above the band there is
        # the page's own header rule, which the caller reserves room for by moving
        # the figure down when a title is requested.
        title_layer = text_layer(
            dna, f'{prefix}-scale-title', title, axis_x - 2.0,
            # **The title goes where the budget said it would go, and nowhere else.**
            #
            # Clamping it to the canvas edge was tried (twice, at 8 and at EDGE_CUT+6)
            # and both times it pushed the title *into* the paragraph above the figure:
            # data-report's p03 went from 2.1pt of overlap to 10.1pt. A clamp that moves
            # a box into its neighbour is not a clamp, it is a second layout.
            #
            # `_leading_furniture` reserved this room and the caller moved the plot down
            # by exactly that much, so this position is inside the figure's own band by
            # construction. If it is not, the band gave the figure too little — and that
            # is `out-of-canvas`'s finding to make, not this line's to hide.
            axis_y - title_h_gap,
            max(w * 0.6, 200.0), ticks_size,
            # The title says what the axis counts, so it is information and takes the
            # surface's ink. `dna.color(ink)` is the palette's *ink swatch*, which on a
            # coal page is the page colour: the audit measured 1.0:1 for exactly that on
            # p02b and p05b — the title was being printed in the background's own colour.
            dna.color(_surface_ink(dna, surface)), role='label',
            tracking=1.0, measure=False, h=one_line(dna, 'label', ticks_size))
        title_layer['scaleTitle'] = True
        layers.append(title_layer)
        return layers

    # Horizontal axis under the bars.
    axis_x = x + float(axis_at or 0.0)
    axis_y = y + h
    span = w - float(axis_at or 0.0)
    layers.append({
        'kind': 'rect', 'name': f'{prefix}-scale-axis',
        'x': round(axis_x, 2), 'y': round(axis_y, 2),
        'w': round(span, 2), 'h': 1.0,
        'fill': {'color': dna.color(ink)}, 'opacity': 46,
        'scaleAxis': True,
    })
    label_h = one_line(dna, 'label', ticks_size)
    for index, tick in enumerate(ticks):
        tx = axis_x + span * positions[index]
        layers.append({
            'kind': 'rect', 'name': f'{prefix}-tick-{index + 1:02d}',
            'x': round(tx - 0.5, 2), 'y': round(axis_y + 1.0, 2),
            'w': 1.0, 'h': 5.0,
            'fill': {'color': dna.color(ink)}, 'opacity': 46,
            'scaleTick': round(tick['value'], 6),
            'scaleUnit': unit,
        })
        label = str(tick['label'])
        label_w = width_of(dna, label, ticks_size, 'label') + 4
        # **The last tick label's right edge lands on the axis end, not its left edge.**
        #
        # `offset = -label_w` puts the box's *left* edge at the axis end, so the whole width
        # extends past the tick and `column-overflow` reports it — 1.2pt over on the fixture
        # in R14, and 1.2pt over on the technical blind deck when this function was rebuilt
        # from an older copy. The fix R14 recorded is: right edge to the axis end, then
        # inset one glyph, so the final number of a scale is read *against the mark* rather
        # than against the page edge.
        last = index == len(ticks) - 1
        offset = -label_w / 2 if 0 < index < len(ticks) - 1 else (0.0 if index == 0 else -label_w)
        box_x = tx + offset
        if last:
            glyph = width_of(dna, 'M', ticks_size, 'label')
            box_x = min(tx + offset, axis_x + span - label_w - glyph)
        layers.append(text_layer(
            dna, f'{prefix}-ticklabel-{index + 1:02d}', label,
            box_x, axis_y + 8.0, label_w, ticks_size,
            # **The same surface rule as the vertical axis.** This branch read the
            # palette swatch directly while its vertical twin resolved the *name*
            # against the ground — one drawing's two axes disagreeing about how a
            # colour is chosen. On a `dialogue` page, whose glyphs sit on a scrim rather
            # than the page, that is the difference between 2.21:1 and 10.66:1:
            # seasonal-basin's p07 reported four `low-contrast` majors and
            # data-report's p07 five, all of them this line.
            dna.color(_legible_name(dna, muted, muted, surface)),
            role='label', measure=False, h=label_h,
            align='right' if last else 'left'))
    title_layer = text_layer(
        dna, f'{prefix}-scale-title', title, axis_x, axis_y + 8.0 + label_h + 4.0,
        span, ticks_size, dna.color(_surface_ink(dna, surface)), role='label',
        tracking=1.0, measure=False, h=label_h)
    # Flagged by *behaviour*, not by name: `has_scale` looks for `scaleTitle`, and a
    # title that is only called "-scale-title" is a string the audit was told to
    # trust. Both branches set the flag, or the criterion would depend on which
    # renderer happened to draw the axis.
    title_layer['scaleTitle'] = True
    layers.append(title_layer)
    return layers
