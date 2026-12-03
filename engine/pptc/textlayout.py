"""Measured text for generated figures.

Figures emit type, and type has to be measured before it is placed: a label that
is 3pt too wide runs into the thing next to it, and a caption whose box is 5pt
short of its own leading is reported as an overflow on a page that looks fine.

Three rules live here, and each one was learned from a real defect:

* **Break lines ourselves, with the engine's one breaker.** PowerPoint's CJK
  breaking opens a line with ``，`` whenever the character before it is a digit —
  ``15.3%，大幅领先`` becomes a line ending in ``15.3%`` and a line starting with a
  comma. That is a typesetting error, so the breaks are decided by the engine and
  handed over as explicit newlines with wrapping off. Round 10 removed the private
  copy of that rule this module used to carry: two breakers are two answers, and
  the page layer and the figure layer were giving different ones for the same
  width. ``measure.wrap`` is the rule now; this module calls it.
* **A Latin word is atomic.** ``DeepSeek-R1``, ``15.3%`` and ``top-5`` are single
  tokens. Breaking inside one is what turned ``ImageNet top-5`` into
  ``ImageNettop-5`` — the space token was dropped on the way back out.
* **A single line's height is one line advance.** A non-wrapping label must be
  emitted with ``lineHeight: 1.0``; otherwise the measurement multiplies its own
  height by the paragraph's leading and reports an overflow that is really just
  the leading. Six event labels on the timeline were flagged that way.
"""

from __future__ import annotations

from .measure import line_height, text_width, wrap
from .voice import REGISTER_KEY, register_for_label, settle_size

__all__ = ['family_for', 'width_of', 'one_line', 'break_lines', 'wrapped',
           'text_layer', 'measure_fn', 'floor_size']


def family_for(dna, role: str) -> str:
    return dna.font(role) if role in dna.fonts else dna.font('body')


def width_of(dna, text, size, role='body', weight='regular', tracking=0.0) -> float:
    return text_width(str(text), family_for(dna, role), size, weight == 'bold', tracking)


def _role_register(role: str) -> str:
    """The register a *font role* implies, for call sites that have no text yet.

    `one_line` is called with a role and a size and nothing else — it answers "how
    tall is one line of this type" for a box that is about to hold a tick or a year
    card. The role is the only signal, so it is the one used: `body` is prose,
    `label`/`caption` are notes, `display` is exempt.
    """
    name = str(role or '').lower()
    if name in ('body', 'prose', 'text'):
        return 'prose'
    if name in ('display',):
        return 'display'
    return 'note'


def one_line(dna, role, size) -> float:
    """The height one unwrapped line of this type occupies, plus 2pt of slack.

    The slack is not cosmetic: the audit treats text as overflowing only when the
    measured height exceeds the box by more than 1pt, so a box exactly equal to
    the line advance sits on the edge of a blocker for no reason.

    The size is floored first, for the same reason `text_layer` floors: a box sized
    from 10.5px type and then filled with 14px type is 3.5px of overflow per line.
    """
    size = settle_size(float(size), _role_register(role))
    return line_height(family_for(dna, role), size) + 2.0


def break_lines(text: str, family: str, size: float, measure: float,
                tracking: float = 0.0) -> list[str]:
    """Break a paragraph into lines, using the engine's one line-breaking rule.

    This function used to carry its own breaker — a second implementation of the
    same two CJK rules, written for figure captions and never reconciled with the
    one ``measure.wrap`` applies to every text box on the page. Two breakers are
    two answers: a caption that broke ``《Attention Is All You Need》`` across a
    line and a body paragraph in the same width that did not meant the page had no
    single idea of how text breaks.

    Round 10 removes the duplicate. ``measure.wrap`` is the rule; this is the name
    the figure layer calls it by. What the figure layer needs and the page layer
    does not — an atomic bracket pair, so a quoted title cannot open one line and
    close the next — lives there too, in ``measure._merge_brackets``, because the
    body text was making exactly the same mistake.

    The prior behaviour worth recording, since it was a real defect and not a
    style preference: ``》，完全基于注意力机制的`` opened a line on p05's Transformer
    caption. The old repair pass tried to pull ``》`` back onto the preceding line,
    found the merge wider than the measure, and gave up — leaving the quote open
    on one line and closed on the next.
    """
    shape = wrap(str(text), family, size, max(16.0, measure),
                 False, tracking, allow_wrap=True)
    return shape.lines or [str(text)]


def wrapped(dna, text, size, width, role='body', weight='regular',
            tracking=0.0, leading=1.5) -> tuple[str, float]:
    """Break the text here and hand PowerPoint the result with wrapping off.

    The size is floored *before* the break, because the number of lines is a
    function of the size and the width: flooring afterwards would keep the line set
    of the smaller type and the reader would get type that has outgrown its breaks.
    """
    size = floor_size(size, str(text))
    family = family_for(dna, role)
    lines = break_lines(str(text), family, size, max(16.0, width), tracking)
    height = len(lines) * line_height(family, size) * leading
    return '\n'.join(lines), height


def floor_size(size: float, text: str = '', name: str = '') -> float:
    """A figure label's size after the readability floor. Declared *per figure*.

    Figure text is drawn by `text_layer`, which is the last place a size is still a
    parameter — after this point the box is already computed from it. So the floor
    has to be applied here, before `wrapped` decides how many lines there are: a
    figure that floors a 10px label to 14px and keeps its two-line box is the
    `text-overflow-y` blocker this engine exists to prevent (round 10's trap 2).

    The register is `voice.register_for_label`: a phrase attached to a mark is an
    annotation and gets the note floor; a passage carried by a figure is prose and
    gets the prose floor. Length decides, not the page.
    """
    if not size or size <= 0:
        return size
    return settle_size(float(size), register_for_label(text, name=name))


def text_layer(dna, name, text, x, y, w, size, colour, *, role='body',
               weight='regular', align='left', tracking=0.0, leading=1.45,
               anchor=None, measure=True, h=None, register=None) -> dict:
    """One text layer whose box is the height its content actually needs.

    ``colour`` passes through untouched: a palette name stays a name so the
    page's per-surface legibility pass can adapt it, an explicit hex stays a value.

    **The size is floored before the box is measured.** `floor_size` is applied here
    rather than by the caller because every figure path funnels through this
    function, and a per-caller floor is a floor that gets forgotten on the fifth
    call site. Raising a size afterwards cannot be repaired: the height is already
    the smaller type's height.
    """
    text = str(text)
    # **A caller that has already decided the register does not get overruled.**
    #
    # `register_for_label` classifies by length — under 24 characters is a note, over is a
    # passage — which is the right default for a caller that only knows the string. A
    # *figure* knows more: its `bodySize` is registered as a note precisely because a
    # sentence under a mark annotates it (see `figrender._PARAM_REGISTER`), and a
    # 100-character timeline caption in a 224pt column is still an annotation. Asking the
    # length question again here re-floored those captions to prose, so they drew 202pt
    # of ink into a 190pt band and p05 reported `text-collision` plus two
    # `out-of-canvas` findings.
    #
    # This is the same precedence `voice.register_of` already gives a `declared` answer,
    # applied to the one path that had a caller with something to say.
    declared = str(register or '').strip().lower()
    register = declared if declared in ('display', 'prose', 'note', 'furniture') \
        else register_for_label(text, name=str(name))
    size = settle_size(size, register)
    if h is None:
        if measure:
            text, h = wrapped(dna, text, size, w, role, weight, tracking, leading)
        else:
            h = one_line(dna, role, size)
    layer = {
        'kind': 'text', 'name': name,
        'x': round(x, 2), 'y': round(y, 2),
        'w': round(max(w, 12.0), 2), 'h': round(max(h, 10.0), 2),
        'text': text, 'font': role, 'size': round(size, 2),
        'color': colour, 'weight': weight,
        # An unwrapped label carries no leading: its box is one line advance.
        'lineHeight': leading if measure else 1.0,
        'align': align, 'fit': 'grow' if measure else 'none',
        'wrap': bool(measure),
        # The register this size was settled in, recorded so the page-level pass does
        # not re-open the question after the box has been computed from the answer.
        REGISTER_KEY: register,
    }
    if tracking:
        layer['tracking'] = tracking
    if anchor:
        layer['anchor'] = anchor
    return layer


def measure_fn(dna, role='label', weight='regular', tracking=0.0,
               text_hint: str = ''):
    """A ``(text, size) -> (w, h)`` callable for ``operators.annotate``.

    The operator holds no font table — this is how it gets one without knowing
    which engine is measuring.

    **It answers at the floored size.** `annotate` uses this to decide how wide a
    label's box must be and where it can go; the label is then emitted through
    `text_layer`, which floors the size again. A measure at 10.5px followed by an
    emission at 14px is a box 25% too narrow — p08's `status` line was placed at
    630.8 in a column ending at 1224 and printed to 1259, a 34.6pt column overflow,
    and the operator had done nothing wrong: it was given the wrong ruler.

    ``text_hint`` is the text the caller is *about* to place, used only for the
    register question (a phrase versus a passage). The size is floored per call
    regardless, because `annotate` may place several labels of different lengths.
    """
    def measure(text: str, size: float) -> tuple[float, float]:
        probe = str(text) or text_hint
        settled = settle_size(float(size), register_for_label(probe, name=''))
        return (width_of(dna, text, settled, role, weight, tracking),
                line_height(family_for(dna, role), settled))

    return measure
