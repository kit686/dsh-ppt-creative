"""Structural facts about a page, as opposed to symptoms and naming conventions.

The audits used to recognise things by what they were *called*: an element whose
name contained ``bar-`` counted as a data figure, one called ``spine-rule`` counted
as typographic rhetoric. That is the difference between a ruler and a rumour — a
name is a label the author chose, not a measurement, and every check that reads a
name can be satisfied by renaming.

Everything here answers a question about *structure and data* only:

    is_data_figure()   does this shape's geometry encode a number, and does that
                       number have a source?
    bound_value()      which number does this element's geometry stand for?
    value_source()     where does that number come from?
    page_dimension()   in what dimension is a set of comparable shapes expressed?

``decorative`` is deliberately *not* consulted here. It is an author's claim that
an element carries no information; that claim is checked where it matters (fill
rate, focal balance) and ignored where it does not (covering type, leaving the
canvas). A module that silently honoured it everywhere is how one flag managed to
switch off four unrelated checks.
"""

from __future__ import annotations

import re

from .measure import text_width

try:                                     # a scale is measured against the canvas
    from .common import CANVAS_W
except Exception:                        # pragma: no cover - import-order safety
    CANVAS_W = 1280.0

# Where a number can be declared as the thing a shape's geometry stands for. Each
# entry is a key the *author* wrote, holding a number; the shape is then measured
# against it. Nothing here inspects a name.
_VALUE_KEYS = ('barWeight', 'value', 'amount', 'metric')

# A text element whose *entire* content is one quantity. "+84%", "71.7", "2 亿",
# "29.4 万美元" — the number is the statement, so the type itself is the drawing.
# A sentence that merely contains a number is prose, not a figure.
_NUMERAL = re.compile(
    r'^\s*[+\-−–]?\s*'
    r'(?P<number>\d{1,3}(?:[,，]\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)'
    r'\s*(?P<unit>%|‰|亿|万|千|倍|×|pt|pp|TWh|GWh|kWh|美元|元|亿参数|个|家|篇|条)?'
    r'\s*$'
)


# A source may be declared on the element, on its page, or on the deck. An element
# that encodes a number nobody can trace is decoration with delusions.
_SOURCE_KEYS = ('source', 'sources', 'cite', 'citation', 'ref')


def _number(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip().replace(',', '').replace('%', '')
        for suffix, scale in (('亿', 1e8), ('万', 1e4), ('k', 1e3), ('M', 1e6)):
            if text.endswith(suffix):
                text = text[: -len(suffix)]
                try:
                    return float(text) * scale
                except ValueError:
                    return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


_UNIT_ONLY = re.compile(r'^\s*(%|‰|亿|万|千|倍|×|pt|pp|TWh|GWh|kWh|美元|元|'
                        r'亿参数|个|家|篇|条|万人|万次)\s*$')


def _adjacent_unit(element, page, dna) -> str | None:
    """A unit that sits beside this element as its own text object.

    Split numerals are a normal typographic construction: ``71.7`` at 96px with a
    small ``%`` set as a separate run beside it. The unit is then a *neighbour*, not
    part of the string, and the element alone looks like an unqualified integer.
    Reading it back out is a geometric question — same line, within one glyph to the
    right — so no element needs to be named ``-unit`` for this to work.
    """
    if page is None:
        return None
    tolerance = glyph_width(element, dna)
    for other in page.elements:
        if other is element or other.kind != 'text':
            continue
        text = str((other.raw or {}).get('text') or '').strip()
        match = _UNIT_ONLY.match(text)
        if not match:
            continue
        same_line = (other.y < element.y + element.h) and (other.y + other.h > element.y)
        if not same_line:
            continue
        gap = other.x - (element.x + element.w)
        if -tolerance <= gap <= tolerance * 8:
            return match.group(1)
    return None


def numeral_text(element, page=None, dna=None) -> tuple[float, str] | None:
    """The single quantity a text element states, if its whole content is one.

    Returns ``(value, unit)``. This is the only place a number is read out of prose,
    so it has to refuse the ambiguous cases rather than guess them:

    * **A bare integer with no unit is not a measurement.** ``2012`` is a year,
      ``01`` is a list index, ``2`` is a count of something unnamed. Treating them
      as quantities makes every numbered list into a data figure.
    * **A quantity with a unit, or with a fraction, is.** ``71.7``, ``+84%``,
      ``230 万`` — the unit or the decimal point is what makes it a measurement.
    * **A unit may be set as its own neighbour** (``71.7`` beside a small ``%``).
      That is resolved geometrically by ``_adjacent_unit``, not by naming.

    The distinction asks whether the text asserts a dimension — a yes/no question
    about the content, not a threshold.
    """
    if element.kind != 'text':
        return None
    text = str((element.raw or {}).get('text') or '').strip()
    if not text:
        return None
    match = _NUMERAL.match(text)
    if not match:
        return None
    raw_number = match.group('number').replace(',', '').replace('，', '')
    try:
        value = float(raw_number)
    except ValueError:
        return None
    unit = (match.group('unit') or '').strip()
    has_fraction = '.' in raw_number
    if not unit and not has_fraction:
        unit = _adjacent_unit(element, page, dna) or ''
        if not unit:
            return None
    return value, unit


def bound_value(element, page=None, dna=None) -> float | None:
    """The number this element's geometry is a drawing *of*, or None.

    A bar segment's length is its ``barWeight``. A data visualisation's geometry is
    its ``data``. A numeral's whole content is its ``value``. Anything else — a
    rule, a frame, a decorative block — has geometry that stands for nothing, and
    no amount of naming makes it stand for something.
    """
    raw = element.raw or {}
    for key in _VALUE_KEYS:
        value = _number(raw.get(key))
        if value is not None:
            return value
    stated = numeral_text(element, page, dna)
    if stated is not None:
        return stated[0]
    if element.kind == 'data' and isinstance(raw.get('data'), dict):
        series = raw['data'].get('values') or raw['data'].get('series')
        if isinstance(series, list):
            numbers = [n for n in (_number(item) for item in series) if n is not None]
            if numbers:
                return sum(numbers)
    if element.kind == 'group' and element.children:
        numbers = [n for n in (bound_value(child, page, dna) for child in element.children)
                   if n is not None]
        if numbers:
            return sum(numbers)
    return None


def value_source(element, page) -> str | None:
    """The source id behind this element's number, or None if untraceable.

    Element-level declaration wins, then the page's ``sources`` list. A deck that
    declares no sources at all cannot award the "carries information" credit to
    anything, which is the correct outcome: an untraceable number is a rumour.
    """
    raw = element.raw or {}
    for key in _SOURCE_KEYS:
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, list) and value:
            first = value[0]
            if isinstance(first, str) and first.strip():
                return first.strip()
    for source in getattr(page, 'sources', None) or []:
        if str(source).strip():
            return str(source).strip()
    return None


def has_scale(page, dna=None) -> bool:
    """Does this page carry a *complete* scale: baseline, numbered ticks, and a title?

    A scale is the difference between a figure and a decoration. Three bars drawn to
    a shared measure tell a reader the quantities are comparable; without an axis
    they do not say comparable *to what*, and without a unit they do not say in what.

    Three conditions, and the third is the one that was missing:

    * a baseline — an element declaring ``scaleAxis``, or a hairline spanning most of
      the page (requiring the flag would let the check pass by omission);
    * at least two elements declaring ``scaleTick`` with a numeric value. Counting the
      numbers rather than trusting a flag is what stops "there is an axis somewhere"
      from being enough;
    * a **title** element (``scaleTitle``) that states the unit. An axis reading
      0 / 3.5 / 7 with no unit is three numbers about nothing: the reader cannot tell
      whether 7 is a count, a percentage or a weight. So when the figure declares a
      unit, the title has to carry it.

    A unit-bearing title is checked against the *declared* unit, not against a style:
    the point is that the figure's own unit reaches the page, and only the figure
    knows what it declared.
    """
    if page is None:
        return False
    baseline = None
    ticks = []
    titles = []
    for element in page.elements:
        raw = element.raw or {}
        if raw.get('scaleAxis') and baseline is None:
            baseline = element
        if raw.get('scaleTick') is not None:
            ticks.append(element)
        if raw.get('scaleTitle'):
            titles.append(element)
    if baseline is None:
        for element in page.elements:
            if element.kind not in ('rect', 'line', 'path'):
                continue
            if getattr(element, 'decorative', False):
                continue
            thin = min(element.w, element.h) <= (glyph_width(element, dna) if dna else 6.0)
            if thin and max(element.w, element.h) >= CANVAS_W * 0.28:
                baseline = element
                break
    if baseline is None or len(ticks) < 2:
        return False
    numbered = [tick for tick in ticks
                if _number((tick.raw or {}).get('scaleTick')) is not None]
    if len(numbered) < 2:
        return False
    if not titles:
        return False
    # The unit the figure declared has to appear in the title. A title that says
    # "SCALE — 0–7" while the marks were measured in `pp` is a caption, not a scale.
    declared = {(element.raw or {}).get('scaleUnit') for element in page.elements}
    declared |= {(element.raw or {}).get('barUnit') for element in page.elements}
    units = {str(unit).strip() for unit in declared if str(unit or '').strip()}
    if not units:
        # No unit anywhere is *not* a pass. It is the exact defect this branch was
        # added for: an axis reading 0 / 3.5 / 7 with nothing saying 7 of what. The
        # earlier form returned True here, so deleting the unit made the criterion
        # happier than keeping it — a check that rewards the failure it exists to
        # catch.
        return False
    title_text = ' '.join(str((title.raw or {}).get('text') or '') for title in titles)
    return any(unit in title_text for unit in units)


def is_data_figure(element, page, dna=None) -> bool:
    """Does this shape encode a number that has a source?

    Three conditions, all structural, all required:

    1. it is not declared ``decorative`` — a shape the author says carries no
       information does not get to carry information for scoring purposes;
    2. its geometry is bound to a number (``bound_value`` is not None);
    3. that number has a source (``value_source`` is not None).

    And one that applies to *figures* rather than to isolated shapes: a mark that
    declares an encoding must sit on a page that carries the scale it is drawn
    against. Without the scale, a proportional shape is an illustration of a
    quantity — the reader can see that one is longer, and cannot see how much longer
    — so it does not earn the credit of being a data figure. The gate is reported
    separately as ``figure-no-scale``; here it only withholds the credit.
    """
    if getattr(element, 'decorative', False):
        return False
    if bound_value(element, page, dna) is None:
        return False
    if value_source(element, page) is not None:
        declared = (element.raw or {}).get('figureId')
        if declared and page is not None and not has_scale(page, dna):
            return False
        return True
    return False


def data_figures(page, dna=None) -> list:
    """Every element on the page whose geometry encodes a sourced number."""
    return [element for element in page.elements
            if is_data_figure(element, page, dna)]


def glyph_width(element, dna=None, fallback_size: float = 12.0) -> float:
    """One glyph of this element's own type, in design units.

    The threshold unit for "is this a visible gap": a gap narrower than a glyph is
    inside a letter, not between two of them. Measured from the element's family
    and size rather than assumed, so the same constant works for a 10pt mono
    footnote and a 96pt display numeral.

    The family is resolved through the deck's own type system when the element does
    not name one, because "half the font size" is not a glyph width at all — it is
    a second guess where the first one failed.
    """
    raw = element.raw or {}
    size = _number(raw.get('size')) or fallback_size
    family = str(raw.get('font') or '')
    if not family and dna is not None:
        family = str(getattr(dna, 'fonts', {}).get('body') or '')
    if not family:
        family = str(getattr(dna, 'fonts', {}).get('body') or '')
    try:
        measured = text_width('M', family, size, False, 0.0)
    except Exception:                      # a family the metric engine cannot load
        measured = 0.0
    if measured > 0:
        return measured
    # Last resort, but named for what it is: the em is the only width the engine
    # can still say something about when the face is unavailable.
    return size * 0.62


