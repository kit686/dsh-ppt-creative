"""Units, colours and raw DrawingML helpers shared by every module.

The whole engine works in *design units*: one unit is one pixel of a 96 dpi
1280x720 canvas, which is exactly 16:9.  Conversion to EMU happens here and
nowhere else, so a design spec is readable as a design, not as a pile of
914400s.
"""

from __future__ import annotations

import math
import re

from lxml import etree
from pptx.dml.color import RGBColor
from pptx.oxml.ns import qn
from pptx.util import Emu

CANVAS_W, CANVAS_H = 1280.0, 720.0  # 16:9 design canvas, 1 unit = 1 px at 96 dpi
# Projectors and TVs crop a percent or two off each edge. Content closer than this
# to the page boundary risks being cut in the room. It lives here rather than in
# ``layout`` because the *scene* has to know it too: page furniture is settled into
# this band at load time, and importing it from layout would be a cycle
# (layout imports scene for Element and Page).
EDGE_CUT = 20.0
EMU_PER_PX = 9525  # 914400 EMU per inch / 96 px per inch

# ------------------------------------------------------- encoding discounts ---
#
# **The one copy of the perception table** (内核-编码搜索-v1.md §5 第 4 条：`amp_eff` 与
# `discount` 用常数表，写在一处，不许散落). `encoding.py` imports these; nothing restates
# them.
#
# **Where these numbers come from — the Director's §8 risk 2 asks this be stated.** They
# are **not** measured in this project. They are the general conclusions of the chart-
# perception literature (position and length are read most precisely; area and angle are
# systematically underestimated; density needs counting), and the Director's spec gives
# them as a table with that provenance. Writing them here makes them look like engine
# constants, so the sentence has to travel with them: **these are borrowed, not measured.**
# A round that wants to claim them as this engine's own readings must first measure them
# on the seven hand-made sample pages.
ENCODING_DISCOUNT = {
    'position': 1.00,   # a shared axis: the highest resolution there is
    'length': 0.95,
    'order': 0.90,      # keeps sequence, drops distance
    'angle': 0.70,      # the pie-chart error
    'thickness': 0.65,  # ring thickness / stroke width: the boundary is hard to judge
    'area': 0.60,       # the square-root effect
    'density': 0.55,    # dot fields: the reader has to count
    'count': 0.50,      # integers only, so the grain is coarse
    # The two the spec names in prose and never gives a discount for. They are derived
    # encodings (§2.2), so their honest scale is the *derived* series and their resolution
    # is at least as good as the arithmetic that produced it; scored at `length`'s 0.95
    # rather than inventing a new constant, because a difference drawn as a length *is*
    # a length.
    'difference': 0.95,
    'timeline-stack': 0.95,
    'ratio': 0.95,
}

# **`REFUSE_BELOW`** is the operating threshold for "these numbers are not worth drawing".
#
# The spec puts the refusal at `amp_eff < 1.2` (§2.5). Under the spec's own formula
# `amp_eff ≤ discount ≤ 1.00` for every honest encoding, so that test refuses *everything*
# — see `engine/pptc/encoding.py`'s docstring for the two-line proof and for what is used
# instead. This constant is the replacement, and it is stated in the unit it is compared
# in: **the numbers' own relative spread**. 0.20 means "the values span less than a fifth
# of their own magnitude"; below that, no channel can separate them by more than ~20% and
# a figure would assert "these are alike" for numbers whose difference is the content.
#
# It is a judgement, not a measurement: the Director's case C (`7, 7, 6, 7`) has spread
# 0.143 and must refuse; case A (`0, 0, 4, 9, 18`) has 1.0 and must draw; case B
# (`12, 18, 9, 7`) has 0.611 and must draw. 0.20 is the only round value between 0.143
# and 0.611 that leaves headroom on both sides.
ENCODING_REFUSE_BELOW = 0.20

FILL_TAGS = (
    'a:noFill',
    'a:solidFill',
    'a:gradFill',
    'a:blipFill',
    'a:pattFill',
    'a:grpFill',
)
_ANCHORS = ('a:ln', 'a:effectLst', 'a:effectDag', 'a:scene3d', 'a:sp3d', 'a:extLst')

_HEX_RE = re.compile(r'^#?([0-9a-fA-F]{6})([0-9a-fA-F]{2})?$')


# --------------------------------------------------------------- geometry --

def emu(value: float) -> Emu:
    """Design units -> EMU."""
    return Emu(int(round(float(value) * EMU_PER_PX)))


def px(value) -> float:
    """EMU -> design units."""
    return float(value) / EMU_PER_PX


def pt(value: float) -> float:
    """Design units -> points."""
    return float(value) * 72.0 / 96.0


def deg(value: float) -> float:
    return float(value or 0.0)


def clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


# ----------------------------------------------------------------- colour --

def parse_color(value, default: str = '#000000'):
    """'#RRGGBB' / '#RRGGBBAA' / 'RRGGBB' -> (RGBColor, opacity|null)."""
    if not isinstance(value, str):
        value = default
    match = _HEX_RE.match(value.strip())
    if match is None:
        match = _HEX_RE.match(default)
    hexpart, alpha = match.group(1), match.group(2)
    colour = RGBColor.from_string(hexpart.upper())
    opacity = None if alpha is None else int(alpha, 16) / 255.0 * 100.0
    return colour, opacity


def add_alpha(clr_el, opacity) -> None:
    """Append <a:alpha> to an <a:srgbClr>; opacity is 0-100."""
    if opacity is None:
        return
    value = clamp(float(opacity), 0.0, 100.0)
    if value >= 99.95:
        return
    for child in clr_el.findall(qn('a:alpha')):
        clr_el.remove(child)
    alpha = etree.SubElement(clr_el, qn('a:alpha'))
    alpha.set('val', str(int(round(value * 1000))))


def srgb(color: str, opacity=None):
    colour, own = parse_color(color)
    el = etree.Element(qn('a:srgbClr'))
    el.set('val', str(colour))
    add_alpha(el, own if opacity is None else opacity)
    return el


# --------------------------------------------------------------- fills -----

def replace_fill(spPr, new_el) -> None:
    for tag in FILL_TAGS:
        for el in spPr.findall(qn(tag)):
            spPr.remove(el)
    if new_el is None:
        return
    anchor = None
    for tag in _ANCHORS:
        found = spPr.find(qn(tag))
        if found is not None:
            anchor = found
            break
    if anchor is not None:
        anchor.addprevious(new_el)
    else:
        spPr.append(new_el)


def no_fill_el():
    return etree.Element(qn('a:noFill'))


def solid_fill_el(color: str, opacity=None):
    el = etree.Element(qn('a:solidFill'))
    el.append(srgb(color, opacity))
    return el


def gradient_fill_el(stops, angle: float = 90.0, kind: str = 'linear',
                     scaled: bool = False, rot_with_shape: bool = True):
    """stops: [{'pos':0-100, 'color':'#rrggbb', 'opacity':0-100}]."""
    el = etree.Element(qn('a:gradFill'))
    el.set('rotWithShape', '1' if rot_with_shape else '0')
    lst = etree.SubElement(el, qn('a:gsLst'))
    ordered = sorted(stops or [], key=lambda s: float(s.get('pos', 0)))
    if not ordered:
        ordered = [{'pos': 0, 'color': '#000000'}, {'pos': 100, 'color': '#ffffff'}]
    for stop in ordered:
        gs = etree.SubElement(lst, qn('a:gs'))
        gs.set('pos', str(int(round(clamp(float(stop.get('pos', 0)), 0, 100) * 1000))))
        gs.append(srgb(stop.get('color', '#000000'), stop.get('opacity')))
    if kind == 'radial':
        path = etree.SubElement(el, qn('a:path'))
        path.set('path', 'circle')
        rect = etree.SubElement(path, qn('a:fillToRect'))
        for side in ('l', 't', 'r', 'b'):
            rect.set(side, '50000')
    else:
        lin = etree.SubElement(el, qn('a:lin'))
        ang = int(round(float(angle) * 60000)) % 21600000
        lin.set('ang', str(ang))
        lin.set('scaled', '1' if scaled else '0')
    return el




# ------------------------------------------------------------ typography ---

def set_typeface(rPr, name: str | None, size_pt: float | None = None,
                 bold: bool | None = None, italic: bool | None = None,
                 color: str | None = None, opacity=None,
                 tracking_pt: float | None = None,
                 latin_name: str | None = None) -> None:
    """Set latin/east-asian/complex-script typefaces + colour + tracking.

    ``latin_name`` separates the Latin face from the CJK face. Without it, a Chinese
    deck sets its numerals and English labels in a CJK face — which is exactly why
    generated decks have numbers that look like they came from a UI dialog. The
    ``a:ea`` slot takes the CJK family and ``a:latin`` the Latin one, so "415 TWh"
    and "算力" can each be set in the face that was drawn for them.
    """
    if size_pt is not None:
        rPr.set('sz', str(int(round(clamp(size_pt, 1, 4000) * 100))))
    if bold is not None:
        rPr.set('b', '1' if bold else '0')
    if italic is not None:
        rPr.set('i', '1' if italic else '0')
    if tracking_pt is not None:
        rPr.set('spc', str(int(round(float(tracking_pt) * 100))))
    ea_name = name
    latin = latin_name or name
    if name or latin_name:
        for tag in ('a:latin', 'a:ea', 'a:cs'):
            for el in rPr.findall(qn(tag)):
                rPr.remove(el)
        for tag, face in (('a:latin', latin), ('a:ea', ea_name), ('a:cs', latin)):
            if not face:
                continue
            el = etree.SubElement(rPr, qn(tag))
            el.set('typeface', face)
    for el in rPr.findall(qn('a:solidFill')):
        rPr.remove(el)
    if color:
        fill = etree.Element(qn('a:solidFill'))
        fill.append(srgb(color, opacity))
        rPr[:0] = [fill]


def set_text_picture_fill(rPr, rid: str, opacity=None, effect=None) -> None:
    """Fill the *glyphs* of a run with a picture.

    ``<a:blipFill>`` is legal inside ``<a:rPr>``: the text stays text — selectable,
    editable, re-typable — while the letters are painted with an image. This is the
    one native PowerPoint mechanism that genuinely fuses type and photography into a
    single object, so it is worth getting exactly right: the fill must precede
    ``a:effectLst`` and the blip needs an explicit ``a:stretch/a:fillRect``.

    ``effect`` applies the same colour treatment a picture would get (``grayscale``
    or ``duotone:#dark:#light``). It matters more here than on a plain picture: a
    photograph sampled behind *thin letterforms* is legible only if its tonal range
    is forced into the page's palette. Untreated, a mid-key image fills the glyphs
    with mid-key values and the headline disappears into the page.
    """
    for tag in ('a:solidFill', 'a:gradFill', 'a:noFill', 'a:pattFill'):
        for el in rPr.findall(qn(tag)):
            rPr.remove(el)
    fill = etree.Element(qn('a:blipFill'))
    fill.set('rotWithShape', '1')
    fill.set('dpi', '0')
    blip = etree.SubElement(fill, qn('a:blip'))
    blip.set(qn('r:embed'), rid)
    if effect == 'grayscale':
        etree.SubElement(blip, qn('a:grayscl'))
    elif isinstance(effect, str) and effect.startswith('duotone'):
        parts = effect.split(':')
        duo = etree.SubElement(blip, qn('a:duotone'))
        duo.append(srgb(parts[1] if len(parts) > 1 else '#000000'))
        duo.append(srgb(parts[2] if len(parts) > 2 else '#ffffff'))
    if opacity is not None and float(opacity) < 99.95:
        mod = etree.SubElement(blip, qn('a:alphaModFix'))
        mod.set('amt', str(int(round(clamp(float(opacity), 0, 100) * 1000))))
    src = etree.SubElement(fill, qn('a:srcRect'))
    for side in ('l', 't', 'r', 'b'):
        src.set(side, '0')
    stretch = etree.SubElement(fill, qn('a:stretch'))
    etree.SubElement(stretch, qn('a:fillRect'))
    rPr.insert(0, fill)




def set_vertical_text(text_frame, mode: str | None) -> None:
    body = text_frame._txBody.find(qn('a:bodyPr'))
    if body is None:
        return
    if mode in ('vert', 'vert270', 'eaVert', 'mongolianVert', 'wordArtVert'):
        body.set('vert', mode)
    elif 'vert' in body.attrib:
        del body.attrib['vert']




# ------------------------------------------------------------- utilities ---

def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def mix(color_a: str, color_b: str, t: float) -> str:
    ca, _ = parse_color(color_a)
    cb, _ = parse_color(color_b)
    return '#' + ''.join(
        '%02X' % int(round(lerp(int(str(ca)[i:i + 2], 16), int(str(cb)[i:i + 2], 16), t)))
        for i in (0, 2, 4)
    )


def relative_luminance(color: str) -> float:
    cr, _ = parse_color(color)
    text = str(cr)

    def channel(raw: int) -> float:
        s = raw / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r = channel(int(text[0:2], 16))
    g = channel(int(text[2:4], 16))
    b = channel(int(text[4:6], 16))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg: str, bg: str) -> float:
    la = relative_luminance(fg) + 0.05
    lb = relative_luminance(bg) + 0.05
    return max(la, lb) / min(la, lb)


