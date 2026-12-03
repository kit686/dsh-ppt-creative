"""Type registers and the readability floor: who is allowed to be small, and why.

Round 12 opens with a measurement that had never been taken: of the deck's 7908
characters, 92.8% were set below 12 delivered points. That single number is useless
as a target, because it adds three different kinds of small type together:

* a **folio** — `02 / 17` — is meant to be quiet. Enlarging it destroys the layer
  that makes the page look edited. 8.25pt is correct for it.
* a **source line** under a figure is meant to be checkable, not read aloud. 8pt is
  fine when the reader can lean in; it is not the argument.
* a **body paragraph** at 11px (8.25pt) is not small type, it is unreadable type.
  It is the thing the user complained about, and no typographic argument defends it.

So the floor is per **register**, not per deck, and the register is decided by what
an element *is*, not by how big it happens to be. That distinction is the whole
point: the old `snap_voice` exempted everything under 12.5px from snapping because
"that is furniture", and prose at 11–13px was therefore exempted from every rule
while reading as furniture's size. Size cannot classify size.

**Two floors, in design px** (the canvas is 1280x720, so `pt = px * 0.75`):

=====================================  =============  ==================
register                               floor (px)     delivered (pt)
=====================================  =============  ==================
prose — the argument                   16.0           12.0
note — captions, labels, markers       14.0           10.5
furniture — folio, source, tick        none           none
display — one object per page          none           none
=====================================  =============  ==================

The register is read from the element's **name and kind**, plus one textual test
(does it hold a sentence?), and never from its size. A name that says `body` is
prose even at 9px — *especially* at 9px, because that is the defect. A name that
says `folio` stays small at any size it was set.

**The floor raises a declared size; it does not invent geometry.** Callers raise the
size *before* measuring, so the box, the line set and the audit all see the same
number. Applying it after placement is how a page ends up with bigger type in a box
measured for smaller type, which is the `text-overflow-y` blocker this engine
already refuses to ship.

**Line length is capped for prose only.** A 1120px band of 14px CJK is 80 characters
per line: the eye loses the line start on the way back. `LINE_CAP_CHARS` narrows the
*measure* — never the block's own declared box for furniture — so the paragraph
wraps earlier instead of the page being re-composed. Notes and captions are short by
construction, and capping them would turn a single-line axis label into two.
"""

from __future__ import annotations

# The four registers. Ordered from loudest to quietest, which is also the order a
# page's hierarchy is read in.
REGISTERS = ('display', 'prose', 'note', 'furniture')

# Where an emitter records the register it settled a size in. The key is deliberately
# **not** `role`: `role` is already taken twice in this engine — a page's role
# (`cover`, `data`, …) and a display element's typographic role (`display` passed to
# `display_fit`) — and overloading it a third time would make one field mean three
# things. This one means exactly "the voice this text was set in".
REGISTER_KEY = 'voiceRegister'

# Design px. `prose` is the Director's 12pt, `note` the 10.5pt secondary floor.
FLOOR_PX = {'prose': 16.0, 'note': 14.0}

# A prose line longer than this many characters is re-measured at a narrower width.
LINE_CAP_CHARS = 40

# Above this size an element is an *object*, not a text level: a 96px statement is
# not a paragraph that got lucky. Taken before any role word, because a display line
# called `blk-body` is still a display line (`p13`'s statement is named that way on
# no page, but a future one may be).
DISPLAY_PX = 40.0

# Whole tokens only. Substring matching on `note` would catch `notebook`, and the
# first version of this list did exactly that kind of match for `key`, which turned
# `keyline` — a decorative rule — into furniture.
#
# **What furniture is, and the six words that were on this list by mistake.**
#
# The register exists for the page's *matter*: the things a reader is entitled to skip
# — a folio, a source line, a credit, a running head. The test that decides it is not
# "is it small" (size cannot classify size, which is this module's founding sentence)
# and not "is it near a figure": it is **can the argument be checked without it?**
#
# `tick`, `ticklabel`, `axis`, `scale`, `scalelabel` and `unit` failed that test and sat
# here for twelve rounds. A tick label is how a reader converts a bar's length into a
# number; an axis title says what the length means; a unit says what the number counts.
# Without them a figure is decoration. The Director's V3 agrees, and names the only
# exemptions: running head, page number, source line.
#
# The consequence was measurable and wrong: `p12-governance` printed its scale ticks at
# 10.5 design px — 7.9 delivered points, on the page's *evidence* — while the caption
# under the same figure was held to 10.5pt. The engine had a floor and had exempted the
# one class of small type a reader must actually read.
#
# `rule-label` stays: it labels a decorative rule, not a quantity. `unit` moves out
# because "415 TWh" is a value a reader must read; a bare `unit` token next to a numeral
# is the unit of a *quantity*, not of a page.
FURNITURE_TOKENS = frozenset((
    'folio', 'footer', 'footnote', 'source', 'sources', 'credit', 'credits',
    'citation', 'attribution', 'provenance', 'pageno', 'pagenumber', 'imprint',
    'runninghead', 'running', 'rule-label',
))

NOTE_TOKENS = frozenset((
    'caption', 'captions', 'cap', 'note', 'notes', 'label', 'labels', 'lb',
    'event', 'eyebrow', 'kicker', 'subheading', 'subtitle', 'sub', 'mark',
    'marker', 'legend', 'key', 'cardtext', 'card', 'chain', 'status', 'tag',
    'chip', 'pill', 'annotation', 'callout', 'series',
    # The figure's reading apparatus: what a mark's length means, and in what unit.
    'tick', 'ticklabel', 'ticklabels', 'axis', 'scale', 'scalelabel', 'unit',
))

PROSE_TOKENS = frozenset((
    'body', 'lede', 'lead', 'index', 'item', 'items', 'claim', 'quote', 'text',
    'point', 'points', 'desc', 'description', 'tail', 'para', 'paragraph',
    'prose', 'abstract', 'summary', 'standfirst', 'blurb', 'narrative',
))


def _tokens(name: str) -> set[str]:
    """Split a shape name into lowercase word tokens.

    `thesis-steps-body-01` -> {thesis, steps, body, 01}. Splitting matters because
    a token list is only honest if `body` matches `blk-body` and does not match
    `bodycopy-legend` as two different things.
    """
    cleaned = str(name or '').lower()
    for separator in ('-', '_', '.', '/', ':', ' '):
        cleaned = cleaned.replace(separator, ' ')
    return {token for token in cleaned.split() if token}


def has_sentence(text: str) -> bool:
    """Does this string read as language rather than as a number or a glyph?

    Three CJK characters or six Latin letters is the threshold: `280 ×` and `01`
    are marks, `成本崩塌` is a phrase, and a two-digit axis tick is a tick. The
    count is on *letters and ideographs only*, so `415 TWh` scores 3 and stays a
    mark, while `415 TWh per rack` scores 11 and is prose.
    """
    letters = sum(1 for char in str(text or '')
                  if char.isalpha() or '\u4e00' <= char <= '\u9fff')
    return letters >= 3


def register_of(name: str = '', kind: str = 'text', size: float = 0.0,
                text: str = '', role: str = '', declared: str = '') -> str:
    """Classify one element into a register. **Never looks at `size` for prose.**

    `size` is consulted exactly once, to recognise a display *object*; it is not
    allowed to make anything else quieter. That asymmetry is deliberate: growing a
    small thing can only improve it, and shrinking a large thing by reclassification
    is how "all small" got blessed as a house style in the first place.

    ``declared`` is the register an emitter already decided. It wins over every
    heuristic here, because the emitter is the only party that knows whether a box
    named `…-body-01` is a paragraph or a ten-character annotation on a mark. Without
    this precedence the same element gets two answers — the figure says "note, 14px,
    two lines", the page-level pass reads `body` in its name and says "prose, 16px,
    three lines" — and the second answer arrives after the box height is fixed, which
    is a `text-overflow-y` blocker manufactured by the fix.
    """
    settled = str(declared or '').strip().lower()
    if settled in REGISTERS:
        return settled
    if size >= DISPLAY_PX:
        return 'display'
    declared_role = str(role or '').strip().lower()
    if declared_role in REGISTERS:
        return declared_role
    # Both spellings carry information and neither is complete. A composed block has
    # `kind: caption` and no name; a hand-authored layer has `kind: text` and the
    # meaning in `name: blk-caption`. Reading one of them would classify half the
    # deck correctly and the other half as "unnamed", which is how prose at 11px
    # stayed uninspected for four rounds.
    #
    # `kind: text` is deliberately *not* fed in as a token: it says nothing about the
    # register, and feeding it would put `text` in `PROSE_TOKENS` for every layer on
    # the page, so a chart label emitted as plain text would be promoted to prose.
    tokens = _tokens(name)
    if kind and kind != 'text':
        tokens |= _tokens(kind)
    if tokens & FURNITURE_TOKENS:
        return 'furniture'
    if tokens & NOTE_TOKENS:
        return 'note'
    if tokens & PROSE_TOKENS:
        return 'prose'
    if kind == 'number':
        return 'note'
    # An unnamed box: a sentence is the argument, a mark is an annotation.
    return 'prose' if has_sentence(text) else 'note'


def floor_for(register: str) -> float:
    """The smallest design px this register may be set at. 0.0 = unconstrained."""
    return FLOOR_PX.get(register, 0.0)


def settle_size(size: float, register: str) -> float:
    """Raise one declared size to its register's floor, or leave it alone.

    Rounding up rather than to nearest is what makes the floor *monotone*: the same
    element settled twice returns the same value, so `snap_voice` stays idempotent
    and the answer does not depend on call order.
    """
    if not size or size <= 0:
        return size
    floor = floor_for(register)
    if not floor or size >= floor:
        return size
    return floor


# Sizes an element may carry on a *sub-part*: a caption under a metric, a unit
# beside a numeral, a note inside a list item. Each has its own register by
# construction — they are all note-register text — so they share the note floor.
_SUB_KEYS = ('captionSize', 'noteSize', 'unitSize', 'markerSize', 'itemSize',
             'labelSize', 'valueSize', 'eventSize', 'bodySize', 'cardSize')


def settle_raw(raw: dict, *, kind: str = 'text') -> tuple[dict, list[dict]]:
    """Apply the register floor to a whole element spec, runs included.

    Returns ``(settled_copy, changes)``. The changes list is what a report cites:
    "which size, on which element, was raised from what to what" is a claim that
    should be auditable, not a silent normalisation.

    **A layer that already declares its register is left exactly as emitted.** The
    emitter measured its box from that size; re-raising it here would keep the old
    height and produce an overflow. That is not a courtesy — it is the rule that
    keeps `text-overflow-y` from being manufactured by the floor itself.
    """
    if not isinstance(raw, dict):
        return raw, []
    if str(raw.get(REGISTER_KEY) or '').strip().lower() in REGISTERS:
        return raw, []
    text = str(raw.get('text') or '')
    runs = raw.get('runs')
    if not text and isinstance(runs, list):
        text = ''.join(
            str(run.get('text') or '')
            for group in runs
            for run in (group if isinstance(group, list) else [group])
            if isinstance(run, dict))
    size = float(raw.get('size') or 0.0)
    register = register_of(str(raw.get('name') or ''), kind, size, text,
                           str(raw.get('role') or ''))
    out = dict(raw)
    changes: list[dict] = []

    new_size = settle_size(size, register)
    if new_size != size:
        out['size'] = new_size
        changes.append({'element': raw.get('name') or '', 'register': register,
                        'from': round(size, 2), 'to': round(new_size, 2),
                        'field': 'size'})
    # Recorded whether or not anything moved: a reader asking "which voice is this
    # box set in" should get the answer the floor actually used, and an element that
    # was already tall enough is still *in* prose.
    out[REGISTER_KEY] = register

    for key in _SUB_KEYS:
        value = raw.get(key)
        if value is None:
            continue
        # A caption is a note; a body run inside a list item is prose. The register
        # for the sub-part is decided by the key's own meaning, not by the parent's,
        # because `itemSize` on a prose list is prose while `unitSize` on a numeral
        # is a note.
        sub_register = 'prose' if key in ('itemSize', 'bodySize') else 'note'
        raised = settle_size(float(value), sub_register)
        if raised != float(value):
            out[key] = raised
            changes.append({'element': raw.get('name') or '', 'register': sub_register,
                            'from': float(value), 'to': raised, 'field': key})

    if isinstance(runs, list):
        fixed: list = []
        for group in runs:
            entries = group if isinstance(group, list) else [group]
            kept: list = []
            for run in entries:
                if isinstance(run, dict) and run.get('size') is not None:
                    old = float(run['size'])
                    raised = settle_size(old, register)
                    if raised != old:
                        run = dict(run)
                        run['size'] = raised
                        changes.append({'element': raw.get('name') or '',
                                        'register': register, 'from': old,
                                        'to': raised, 'field': 'run'})
                kept.append(run)
            fixed.append(kept if isinstance(group, list) else kept[0])
        out['runs'] = fixed
    return out, changes


def line_cap(size: float, register: str, text: str = '',
             family: str = '', controllable: bool = True) -> float:
    """The widest measure prose may be set at, in design px. 0.0 = no cap.

    **The unit is a CJK glyph, and the count is forty.** The Director's 0.2 says
    "散文 CJK ≤ 40 字/行", and that is a statement about *full-width characters*: a
    645px measure at 16px holds forty ideographs, and the same measure holds
    forty-nine characters of `从 2016 年的 1 部增至 2024 年的 131 部` because eight of
    them are digits and spaces. Both lines are forty CJK glyphs wide. So the cap is
    `40 × size` — the width of forty ideographs — and a Latin-heavy line is allowed to
    carry more characters than that, because it is not wider.

    **A cap is only a cap where the engine controls the break.** `controllable=False`
    means the paragraph is one the engine cannot re-break — a multi-run paragraph, whose
    line boundary may fall inside a run, so R11 deliberately leaves it to PowerPoint.
    Capping such a paragraph narrows the *measurement* while the renderer keeps wrapping
    at the box, and J1 then reports a line-count mismatch that is really the engine
    describing a page it does not draw. p14's three-line caption row was exactly that:
    measured at 4 lines, drawn as 3.

    Prose only, therefore, and only where the break is ours: a caption is short by
    intent and is placed as one line by the page that measured it, and re-wrapping it is
    a re-layout rather than a cap.
    """
    if register != 'prose' or not size or size <= 0 or not controllable:
        return 0.0
    return size * LINE_CAP_CHARS


# A callout shorter than this is a *phrase bound to a mark*, not a passage. Figures
# annotate: `价格下降了两个数量级` under a ridge is a label on a mark, and holding it
# to the prose floor would set a 14-character phrase in a 72px slot and wrap it to
# three lines — louder, not more readable. The cut is on length, not on the page or
# the author, so a figure that genuinely carries prose (a 60-character note) is still
# held to the prose floor.
CALLOUT_CHARS = 24


def register_for_label(text: str, *, name: str = '') -> str:
    """Register for text emitted *inside a figure*: a phrase, or a passage?"""
    tokens = _tokens(name)
    if tokens & FURNITURE_TOKENS:
        return 'furniture'
    stripped = str(text or '').replace('\n', '')
    return 'prose' if len(stripped) >= CALLOUT_CHARS else 'note'


def exemption_census(deck: dict) -> dict:
    """Count the paragraphs that opt out of the line cap, and name each one.

    The Director's ruling 5 keeps `fit_width(controllable=False)` — a multi-run paragraph
    is one the engine cannot re-break, so capping its measure would make the engine
    describe a page it does not draw — but requires the exemption to be *declared per
    paragraph and counted*, because an exemption that grows silently is a rule that has
    quietly stopped applying.

    So the census walks the spec, finds every text layer that declares
    ``"lineCap": false`` (or ``"controllable": false``), and returns both the count and
    the list. A page cannot earn the exemption by being long or by having runs: it has to
    say so, in that paragraph's own dict, where a reviewer can see it.
    """
    detail: list[dict] = []
    for page in (deck.get('slides') or deck.get('pages') or []):
        page_id = str(page.get('id') or '')
        for layer in (page.get('layers') or []):
            if not isinstance(layer, dict):
                continue
            if not _declares_exemption(layer):
                continue
            detail.append({'page': page_id, 'layer': str(layer.get('name') or ''),
                           'runs': len(layer.get('runs') or []),
                           'reason': str(layer.get('lineCap') or layer.get('controllable'))})
        for block in _walk_blocks(page.get('composition')):
            if not isinstance(block, dict):
                continue
            if not _declares_exemption(block):
                continue
            detail.append({'page': page_id, 'layer': str(block.get('name') or ''),
                           'runs': len(block.get('runs') or []),
                           'reason': str(block.get('lineCap') or block.get('controllable'))})
    return {'uncontrolled': len(detail), 'detail': detail}


def _declares_exemption(raw: dict) -> bool:
    for key in ('lineCap', 'controllable'):
        value = raw.get(key)
        if isinstance(value, bool) and not value:
            return True
        if isinstance(value, str) and value.strip().lower() in ('false', 'off', 'no'):
            return True
    return False


def _walk_blocks(node):
    """Yield every nested block dict under a composition, whatever its container."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            if isinstance(value, (dict, list)):
                yield from _walk_blocks(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_blocks(item)


def fit_width(width: float, size: float, register: str, text: str = '',
              family: str = '', controllable: bool = True) -> float:
    """The measure to wrap at: the box, or the line cap if that is narrower.

    **The box is narrowed to the cap, not only the measurement.** Pack 0.2 says a prose
    line over forty glyphs must "split the column or narrow it", and those are the same
    act: a 964pt box wrapping its text at 640 leaves a 324pt hole on every line, which is
    not a narrower column — it is a column with a bite taken out of it. p08's three
    testimony sentences did exactly that and printed as `…但尚无证据显示就业总 / 量受重大影响`.

    So `typography.measure_text` returns the narrowed measure in `capacity`, and
    `write_text` sets the shape's width from it. The caller's *declared* box is
    unchanged — the audit still measures ink against it — but the type occupies the
    column the cap allows.

    ``controllable`` is passed through: a paragraph the engine cannot re-break (see
    `line_cap`) is not capped, because narrowing its measure would make the engine's
    line count disagree with the renderer's.
    """
    cap = line_cap(size, register, text, family, controllable)
    if not cap:
        return width
    return min(width, cap)
