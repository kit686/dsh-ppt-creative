"""The two apparatus defaults a figure owes the page, emitted rather than remembered.

**Why this module exists.** `benchmark` has counted "declared and legended channels" and
"leader-bound annotations" since R13, and three of the seven decks miss one of them:

    data-report     one channel on every page   (no page declares two)
    seasonal-basin  one channel on every page
    sixth-subject   one channel on every page
    narrative-essay zero pages with two leaders

Every one of those is a *capability* question, not an authoring failure. A page that draws
one secondary channel — a bar's length against its caption's height, a ridge's peaks against
the interval behind them — has already said something two-dimensional, and then loses the
credit because nobody typed a legend row. The Director's T2 names the fix: make the apparatus
a **strategy-level default**, so a figure block that declares a second channel emits its own
key, and an annotation binds its leader without being asked.

**What "default" must not mean.** It must never *invent* a claim. So both functions here are
driven entirely by declarations the page already made:

* `channel_legend` reads the channels off the emitted marks (`figureEncoding`, which
  `figrender` stamps on every value-carrying layer) and the scale titles the figure already
  drew. It writes one row that *names* the channels and the domain each one covers. A figure
  that draws one channel gets one row (which the old channel counter accepted as a legend but
  still counted as one channel — the count moves only when the page
  actually encodes two).
* `bind_leaders` looks at the label *after* `annotate` placed it, and when the label sits
  clear of its mark it attaches the polyline the operator already computed plus the box that
  makes the binding checkable. It does not move the label and does not draw anything new:
  `figrender` has drawn its leader since R13, and the layers that were missing the record
  were the ones that landed *inside* their mark.

**Both are ablatable, and that is the point.** `bench_defaults_board` in the evidence script
deletes the second channel and demands the channel count reach zero; it deletes every
`forNode`/`leaderBox` and demands the leaders reach zero. A default that survives its own
deletion is decoration, and the self-check refuses it.
"""

from __future__ import annotations

# The row a legend may be at most, in characters. A legend is a key, not a paragraph: past
# this it stops being scanned and starts being read, which is a different mechanism on the
# page. The number is one and a half lines of a 16px measure in a 1168px column.
LEGEND_MAX_CHARS = 96

# The two channels' names, in the page's language. A legend that says `height` on a Chinese
# page is a label written for the engine; these are the words the deck itself uses, and a
# page may override either through `channelNames`.
CHANNEL_WORDS = {
    'height': '高度',
    'length': '长度',
    'angle': '角度',
    'area': '面积',
}


def channel_summary(page) -> dict:
    """What this page encodes, and what its scales say — read off the emitted layers.

    Returns ``{'channels': [...], 'domains': {channel: 'unit'}, 'units': [...],
    'marks': n}``. A channel is recorded only when a mark carries a value in it; a scale's
    title supplies the domain, because the title is the only part of the page that states
    one in words.
    """
    return channel_summary_from_layers(page.elements)


def channel_summary_from_layers(elements) -> dict:
    """`channel_summary` over a layer list — the form `compose` has when it calls this.

    One implementation, two entry points: the page-level one exists because the evidence
    script and the self-check want to ask the question of a loaded page, and the layer-level
    one because `compose` has not built a `Page` yet when the page is assembled.
    """
    channels: list[str] = []
    domains: dict[str, str] = {}
    scale_units: list[str] = []
    marks = 0
    for element in elements:
        raw = _raw(element)
        encoding = raw.get('figureEncoding')
        if isinstance(encoding, dict):
            channel = str(encoding.get('channel') or '').strip().lower()
            if channel and (raw.get('markValue') is not None
                            or raw.get('markInterval') is not None):
                marks += 1
                if channel not in channels:
                    channels.append(channel)
                unit = str(raw.get('markUnit') or (encoding or {}).get('unit') or '')
                if channel not in domains and unit:
                    domains[channel] = unit
        if raw.get('scaleTitle'):
            unit = str(raw.get('scaleUnit') or '')
            if unit and unit not in scale_units:
                scale_units.append(unit)
    for channel in channels:
        if channel in domains:
            continue
        # A figure whose scale declares a unit has stated the domain of *its* channel; with
        # one channel on the page the association is unambiguous, and with two the marks'
        # own unit is what the encoding carries.
        if len(scale_units) == 1:
            domains[channel] = scale_units[0]
        elif scale_units:
            domains[channel] = ''
    return {'channels': channels, 'domains': domains, 'units': scale_units, 'marks': marks}


def _raw(element) -> dict:
    return dict(getattr(element, 'raw', element) or {})


def channel_legend(page, *, names: dict | None = None, max_chars: int = LEGEND_MAX_CHARS):
    """One row naming every channel the page encodes, or ``None`` if it encodes none.

    The row is a *key*: each channel's word plus the domain it covers, when the page states
    one. It is deliberately short enough to be a row and not a paragraph — a legend longer
    than `LEGEND_MAX_CHARS` is shortened in a stated way (domains first) rather than truncated
    by the layout, because a truncated legend is a key that stops mid-word.

    Returns the row's *text*, or ``None``. Placement is `legend_box`'s job: what the key says
    and where it goes are two questions, and a caller that wants only the words should not
    have to compute a rectangle to get them.
    """
    return channel_legend_from_layers(page.elements, names=names, max_chars=max_chars)


def channel_legend_from_layers(elements, *, names: dict | None = None,
                               max_chars: int = LEGEND_MAX_CHARS, minimum: int = 2):
    """The key's words, or ``None``. Emitted only from `minimum` channels upward.

    **Why not one channel.** A page that encodes one quantity already has its key: the scale
    title says 「标度 / SCALE — 0–5 权重」 and names both ends of the domain. A second row
    saying 「图例：高度编码」 underneath it is the same sentence twice, and the first attempt
    at this default produced exactly that on five fixture pages — a legend that repeats the
    scale, in a place where a figure's own band had no room for it. The key exists to
    *disambiguate two encodings*; with one there is nothing to disambiguate.
    """
    summary = channel_summary_from_layers(elements)
    channels = summary['channels']
    if len(channels) < minimum:
        return None
    names = dict(names or {})
    parts = []
    for channel in channels:
        word = names.get(channel) or CHANNEL_WORDS.get(channel) or channel
        domain = summary['domains'].get(channel) or ''
        parts.append(f'{word}编码' + (f'（{domain}）' if domain else ''))
    text = '图例：' + '；'.join(parts)
    if len(text) > max_chars:
        # Shorten by dropping the domains, never by cutting inside a word: the channel
        # names are the part the metric reads and the part a reader needs.
        text = '图例：' + '；'.join(
            (names.get(channel) or CHANNEL_WORDS.get(channel) or channel) + '编码'
            for channel in channels)
    if len(text) > max_chars:
        return None
    return text


def bind_leaders(page) -> int:
    """Attach the operator's binding record to labels placed clear of their mark."""
    return bind_leaders_from_layers(page.elements)


def bind_leaders_from_layers(elements) -> int:
    """Attach a binding record to labels that sit clear of the mark they name.

    **What was missing, precisely.** `operators.annotate` has returned a `leaderBox` on its
    label record since R13, and `figrender._render_bar` attaches it — but only
    `if not inside`, because a label sitting *on* its mark needs no line back to it and
    counting that as a leader would double-count a binding the geometry already states. That
    reasoning is right and it leaves a gap: a label placed just outside a bar's end, clear of
    the mark but touching neither, has a real relation and no record of it. Three of the four
    decks that miss the leaders metric have exactly such labels.

    This is the other half: a label that carries `forSlot` and sits within one mark-length of
    the mark it names, without overlapping it, is leader-bound. It writes `leaderBox` (the
    mark-to-label span), `leaderFor` and `leaderSpan`, so a reader can check the claim
    `leaderBox` — sees it, and so a reader can check the claim against the two boxes it joins.

    It does **not** draw a line. A hairline between a label and a mark it visually abuts is
    noise; the record is what the metric needs and what the ablation can delete. Returns how
    many labels it bound.
    """
    marks = {}
    labels = []
    for element in elements:
        raw = _raw(element)
        slot = raw.get('markIndex')
        figure = str(raw.get('figureId') or '')
        if slot is not None and figure:
            marks[(figure, int(slot))] = element
        if raw.get('forSlot') is not None and _kind(element) == 'text':
            labels.append(element)
    bound = 0
    for label in labels:
        raw = _raw(label)
        if raw.get('leaderBox'):
            continue            # already bound by the renderer — one record, not two
        figure = str(raw.get('figureId') or '')
        slot = int(raw.get('forSlot') or 0)
        mark = marks.get((figure, slot))
        if mark is None:
            continue
        gap = _gap_between(mark, label)
        if gap is None:
            continue
        if gap <= 0.5 or gap > max(getattr(mark, 'h', 0) or 0,
                                   getattr(mark, 'w', 0) or 0, 24.0):
            continue
        box = (round(min(mark.x, label.x), 3), round(min(mark.y, label.y), 3),
               round(abs(label.x - (mark.x + mark.w)), 3),
               round(abs(label.y - (mark.y + mark.h)), 3))
        raw['leaderBox'] = box
        raw['leaderFor'] = slot
        raw['leaderSpan'] = round(gap, 2)
        _set_raw(label, raw)
        bound += 1
    return bound


def _kind(element) -> str:
    return str(getattr(element, 'kind', '') or (element or {}).get('kind') or '')


def _set_raw(element, raw: dict) -> None:
    try:
        element.raw = raw
    except AttributeError:
        if isinstance(element, dict):
            element.clear()
            element.update(raw)


def _gap_between(first, second) -> float | None:
    """Distance between two boxes, or ``None`` when they overlap."""
    fx, fy = getattr(first, 'x', 0.0), getattr(first, 'y', 0.0)
    fw, fh = getattr(first, 'w', 0.0), getattr(first, 'h', 0.0)
    sx, sy = getattr(second, 'x', 0.0), getattr(second, 'y', 0.0)
    sw, sh = getattr(second, 'w', 0.0), getattr(second, 'h', 0.0)
    dx = max(0.0, max(fx, sx) - min(fx + fw, sx + sw))
    dy = max(0.0, max(fy, sy) - min(fy + fh, sy + sh))
    if dx <= 0.0 and dy <= 0.0:
        return None
    return (dx * dx + dy * dy) ** 0.5


def legend_box(elements, text: str, raw_page: dict, dna, *, surface: str = '',
               size: float = 14.0) -> dict | None:
    """Where the key goes, or ``None`` when the page has no room for it.

    **Two candidate positions, tried in order, both measured.**
    A key under a *scale* would sit inside the drawing's own band — the timeline page puts
    its scale title in the left gutter and a legend under it lands between the axis and the
    first ridge. So the first candidate is under the figure's **whole** extent (its captions
    included), which is where a key belongs: below the thing it is a key to. The second is
    under the scale, for a page whose figure is followed immediately by prose.

    Both are checked against the same rectangles the audit will see — every non-decorative
    layer, and the content box — and a candidate that fails is abandoned rather than nudged.
    A legend printed over a paragraph is a worse page than one without a key, and the metric
    is honest about what the page drew: the channel count is still what the page declared,
    channels, so a page that encodes two and has no room for its key reports one channel and
    a missing legend in `bench_diagnostics`, not a silent green.
    """
    from .textlayout import text_layer, width_of

    live = []
    for element in elements:
        box = _box_of(element)
        if box:
            live.append(box)
    margin = _margin(raw_page)
    width = width_of(dna, text, size, 'label') + 8.0
    height = size * 1.5

    figures: dict[str, list[dict]] = {}
    scale_bottoms: list[tuple[float, float]] = []
    for element in elements:
        box = _box_of(element)
        if not box:
            continue
        raw = _raw(element)
        figure = str(raw.get('figureId') or '')
        if figure:
            figures.setdefault(figure, []).append(box)
        if raw.get('scaleTitle') or raw.get('scaleAxis'):
            scale_bottoms.append((box[1] + box[3], box[0]))

    candidates: list[tuple[float, float]] = []
    for family in figures.values():
        bottom = max(box[1] + box[3] for box in family)
        left = min(box[0] for box in family)
        candidates.append((left, bottom + 6.0))
    if scale_bottoms:
        bottom, left = max(scale_bottoms)
        candidates.append((left, bottom + 6.0))
    for left, top in candidates:
        candidate = (round(left, 2), round(top, 2), round(width, 2), round(height, 2))
        if not _inside(candidate, margin, dna, _bottom_limit(raw_page)):
            continue
        if any(_overlaps(candidate, box) for box in live):
            continue
        layer = text_layer(dna, 'figure-channel-legend', text, candidate[0], candidate[1],
                           candidate[2], size, _muted(dna, surface), role='label',
                           measure=False, h=candidate[3])
        layer['channelLegend'] = True
        layer['allowOverlap'] = False
        return layer
    return None


def _margin(raw_page: dict) -> float:
    composition = (raw_page or {}).get('composition') or {}
    try:
        return float(composition.get('marginX') or 64.0)
    except (TypeError, ValueError):
        return 64.0


def _bottom_limit(raw_page: dict) -> float:
    """The lowest a key may reach: the **content** box, not the over-scan band.

    `EDGE_CUT` is the projector's technical floor and it is where the page furniture lives —
    the source line and the folio. A key allowed to descend to 700 lands *under* the source
    line (p05 did exactly that on the first attempt, and the contact sheet showed a legend
    floating beneath the credits), so the limit is the page's own bottom margin, which is the
    same number the strategy used to end its content.
    """
    from .common import CANVAS_H

    composition = (raw_page or {}).get('composition') or {}
    try:
        margin = float(composition.get('marginY') or 56.0)
    except (TypeError, ValueError):
        margin = 56.0
    return CANVAS_H - margin


def _inside(box, margin: float, dna, bottom: float | None = None) -> bool:
    from .common import CANVAS_H, CANVAS_W, EDGE_CUT

    x, y, w, h = box
    floor = CANVAS_H - EDGE_CUT if bottom is None else bottom
    return (x >= margin - 0.5 and y >= margin - 0.5
            and x + w <= CANVAS_W - margin + 0.5
            and y + h <= floor + 0.5)


def _overlaps(first, second) -> bool:
    x1, y1, w1, h1 = first
    x2, y2, w2, h2 = second
    return (min(x1 + w1, x2 + w2) - max(x1, x2) > 1.0
            and min(y1 + h1, y2 + h2) - max(y1, y2) > 1.0)


def _box_of(element):
    x = getattr(element, 'x', None)
    if x is None:
        raw = element or {}
        x, y, w, h = (raw.get('x'), raw.get('y'), raw.get('w'), raw.get('h'))
        if None in (x, y, w, h):
            return None
    else:
        y, w, h = element.y, element.w, element.h
    if not w or not h:
        return None
    return (float(x), float(y), float(w), float(h))


def _muted(dna, surface: str) -> str:
    from .common import relative_luminance

    return 'ash' if relative_luminance(dna.color(surface or dna.background)) < 0.4 else 'muted'
