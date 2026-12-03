"""Build a .pptx from a validated spec.

Design rules enforced here rather than in the spec:

* every visible element is a native PowerPoint object — text stays text, shapes
  stay shapes, pictures stay pictures, so the deck opens editable;
* pictures are never used as a page: a full-page raster is only produced when the
  author explicitly asks for a photographic bleed;
* the canvas is 16:9 at 1280x720 design units, which lands on exactly
  13.333in x 7.5in, the standard widescreen size.
"""

from __future__ import annotations

import math
import os
import tempfile

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

from .charts import draw_data
from .common import (
    CANVAS_H, CANVAS_W, EMU_PER_PX, emu, gradient_fill_el, no_fill_el, replace_fill,
    solid_fill_el, srgb,
)
from .layout import resolve_page
from .primitives import (
    adjust, apply_fill, apply_stroke, arc_ring_path, custom_geometry, picture_alpha,
    picture_effect, pie_wedge_path, polygon_path, shape_prst, smooth_path,
)
from .scene import Element, Page, Spec, load_spec
from .typography import write_text


class BuildContext:
    """Per-slide state shared by the element renderers."""

    def __init__(self, slide, dna, page: Page, measurements: dict):
        self.slide = slide
        self.dna = dna
        self.page = page
        self.measurements = measurements
        self.registry: list[dict] = []

    def register(self, shape, kind: str, element: Element | None = None) -> None:
        try:
            name = shape.name
        except Exception:
            name = ''
        self.registry.append({
            'name': name or '',
            'kind': kind,
            'element': element.label() if element is not None else '',
            # PowerPoint's own id. `p:timing` can only address shapes by this, and the
            # two ids are unrelated: `name` is ours, `shape_id` is the host's.
            'shape_id': _shape_id(shape),
            'entered': '',
        })

    def registry_by_name(self, name: str) -> dict | None:
        for row in self.registry:
            if row.get('name') == name:
                return row
        return None


# ------------------------------------------------------------- background --

def _grain_png(seed: int = 7) -> str | None:
    path = os.path.join(tempfile.gettempdir(), f'pptc-grain-{seed}.png')
    if os.path.exists(path):
        return path
    try:
        import random
        random.seed(seed)
        width, height = 256, 144
        image = Image.new('L', (width, height))
        pixels = []
        for _ in range(width * height):
            base = 128 + random.randint(-46, 46)
            pixels.append(max(0, min(255, base)))
        image.putdata(pixels)
        image = image.convert('RGBA')
        image.putalpha(52)
        image.save(path)
        return path
    except Exception:
        return None


def _apply_background(ctx: BuildContext, page: Page) -> None:
    bg = page.background or {}
    dna = ctx.dna
    slide = ctx.slide
    colour = bg.get('color') or bg.get('fill') or dna.background

    if isinstance(colour, dict) and 'gradient' in colour:
        fill = etree.Element(qn('p:bg'))
        bg_pr = etree.SubElement(fill, qn('p:bgPr'))
        bg_pr.append(gradient_fill_el(
            [{'pos': s.get('pos', 0), 'color': dna.color(s.get('color', '#000')),
              'opacity': s.get('opacity')} for s in colour['gradient']],
            colour.get('angle', 90)))
        etree.SubElement(bg_pr, qn('a:effectLst'))
        cSld = slide._element.find(qn('p:cSld'))
        old = cSld.find(qn('p:bg'))
        if old is not None:
            cSld.remove(old)
        cSld.insert(0, fill)
    elif isinstance(colour, str) and not bg.get('image'):
        slide.background.fill.solid()
        from pptx.dml.color import RGBColor
        from .common import parse_color
        rgb, _ = parse_color(dna.color(colour))
        slide.background.fill.fore_color.rgb = rgb

    if bg.get('image'):
        source = str(bg['image'])
        if not os.path.isabs(source):
            source = os.path.normpath(os.path.join(ctx.page.raw.get('_base', ''), source))
        if os.path.exists(source):
            _place_full_bleed(ctx, source, bg.get('opacity', 100), bg.get('effect'))

    grain = bg.get('grain')
    if grain is None:
        grain = dna.grain if dna.grain and dna.grain > 0.001 else 0
    if grain:
        path = _grain_png()
        if path:
            picture = ctx.slide.shapes.add_picture(path, emu(-8), emu(-8),
                                                   emu(CANVAS_W + 16), emu(CANVAS_H + 16))
            picture.name = 'grain-texture'
            picture_alpha(picture, max(0.0, min(100.0, float(grain) * 100.0)))


def _place_full_bleed(ctx: BuildContext, source: str, opacity=100, effect=None) -> None:
    picture = ctx.slide.shapes.add_picture(source, emu(0), emu(0), emu(CANVAS_W), emu(CANVAS_H))
    picture.name = f'bleed:{os.path.basename(source)}'
    _crop_cover(picture, source, CANVAS_W, CANVAS_H)
    if opacity is not None:
        picture_alpha(picture, float(opacity))
    picture_effect(picture, effect)
    ctx.register(picture, 'picture')
    # send to back, just above the background
    cSld = ctx.slide._element.find(qn('p:cSld'))
    tree = cSld.find(qn('p:spTree'))
    element = picture._element
    tree.remove(element)
    tree.append(element)
    for node in list(tree):
        if node is element:
            continue
        if node.tag == qn('p:grpSpPr') or node.tag == qn('p:nvGrpSpPr'):
            continue
        node.addnext(element)
        break


def _source_size(path: str) -> tuple[int, int]:
    try:
        with Image.open(path) as image:
            return image.size
    except Exception:
        return (0, 0)


def _crop_cover(picture, path: str, box_w: float, box_h: float) -> None:
    """Crop the picture so it fills the box without distortion."""
    src_w, src_h = _source_size(path)
    if not src_w or not src_h:
        return
    box_ratio = box_w / box_h if box_h else 1.0
    src_ratio = src_w / src_h
    if src_ratio > box_ratio:
        excess = 1.0 - (box_ratio / src_ratio)
        picture.crop_left = excess / 2.0
        picture.crop_right = excess / 2.0
    else:
        excess = 1.0 - (src_ratio / box_ratio)
        picture.crop_top = excess / 2.0
        picture.crop_bottom = excess / 2.0


def _crop_rect(path: str, box_w: float, box_h: float) -> dict:
    src_w, src_h = _source_size(path)
    if not src_w or not src_h:
        return {}
    box_ratio = box_w / box_h if box_h else 1.0
    src_ratio = src_w / src_h
    if src_ratio > box_ratio:
        excess = 1.0 - (box_ratio / src_ratio)
        return {'l': excess / 2.0, 'r': excess / 2.0}
    excess = 1.0 - (src_ratio / box_ratio)
    return {'t': excess / 2.0, 'b': excess / 2.0}


# --------------------------------------------------------------- elements --

def _draw_rect(ctx: BuildContext, element: Element) -> None:
    raw = element.raw
    radius = float(raw.get('radius') or 0)
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if radius > 0 else MSO_SHAPE.RECTANGLE
    shape = ctx.slide.shapes.add_shape(shape_type, emu(element.x), emu(element.y),
                                       emu(max(element.w, 1)), emu(max(element.h, 1)))
    if radius > 0:
        adjust(shape, 'adj', min(0.5, radius / max(1.0, min(element.w, element.h))))
    apply_fill(shape, raw.get('fill') or {'color': raw.get('color', 'accent')}, element.opacity)
    apply_stroke(shape, raw.get('stroke'))
    _name(shape, element)
    ctx.register(shape, 'shape', element)


def _draw_ellipse(ctx: BuildContext, element: Element) -> None:
    raw = element.raw
    shape = ctx.slide.shapes.add_shape(MSO_SHAPE.OVAL, emu(element.x), emu(element.y),
                                       emu(max(element.w, 1)), emu(max(element.h, 1)))
    apply_fill(shape, raw.get('fill') or {'color': raw.get('color', 'accent')}, element.opacity)
    apply_stroke(shape, raw.get('stroke'))
    _name(shape, element)
    ctx.register(shape, 'shape', element)


def _draw_line(ctx: BuildContext, element: Element) -> None:
    raw = element.raw
    x1 = element.x
    y1 = element.y
    x2 = float(raw.get('x2', element.x + element.w))
    y2 = float(raw.get('y2', element.y + element.h))
    if raw.get('arrow'):
        # A directed edge, not a hairline. `arrow` exists because a line that means
        # "this flows into that" cannot be drawn as an undirected segment: two
        # discs joined by a plain line say "related", and the page's claim is
        # "one drives the other". The head is a real DrawingML end, so it stays
        # editable and scales with the stroke.
        _draw_arrow(ctx, element, (x1, y1), (x2, y2))
        return
    connector = ctx.slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, emu(x1), emu(y1),
                                               emu(x2), emu(y2))
    stroke = dict(raw.get('stroke') or {})
    stroke.setdefault('color', raw.get('color') or 'muted')
    stroke.setdefault('width', raw.get('width') or 1.0)
    if raw.get('dash'):
        stroke['dash'] = raw['dash']
    apply_stroke(connector, stroke)
    _name(connector, element)
    ctx.register(connector, 'shape', element)


def _draw_arrow(ctx: BuildContext, element: Element, start, end) -> None:
    """A connector with a triangular head at its far end."""
    x1, y1 = start
    x2, y2 = end
    connector = ctx.slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, emu(x1), emu(y1),
                                               emu(x2), emu(y2))
    stroke = dict(element.raw.get('stroke') or {})
    stroke.setdefault('color', element.raw.get('color') or 'muted')
    stroke.setdefault('width', element.raw.get('width') or 1.0)
    apply_stroke(connector, stroke)
    # `<a:tailEnd>` is the *end* of the connector as declared, which is (x2, y2).
    line = connector.line._get_or_add_ln()
    tail = line.find(qn('a:tailEnd'))
    if tail is None:
        tail = etree.SubElement(line, qn('a:tailEnd'))
    tail.set('type', 'triangle')
    tail.set('w', 'med')
    tail.set('len', 'med')
    _name(connector, element)
    ctx.register(connector, 'shape', element)


def _draw_rule(ctx: BuildContext, element: Element) -> None:
    raw = element.raw
    thickness = float(raw.get('thickness') or 2.0)
    shape = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(element.x),
                                       emu(element.y + element.h / 2 - thickness / 2),
                                       emu(max(element.w, 1)), emu(max(thickness, 0.5)))
    apply_fill(shape, {'color': raw.get('color') or 'accent'}, element.opacity)
    apply_stroke(shape, None)
    _name(shape, element)
    ctx.register(shape, 'shape', element)


def _draw_polygon(ctx: BuildContext, element: Element) -> None:
    raw = element.raw
    points = raw.get('points') or []
    commands = smooth_path(points) if raw.get('curve') else polygon_path(points, None)
    shape = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(element.x), emu(element.y),
                                       emu(max(element.w, 1)), emu(max(element.h, 1)))
    custom_geometry(shape, commands, (element.x, element.y, max(element.w, 1), max(element.h, 1)))
    apply_fill(shape, raw.get('fill') or {'color': raw.get('color', 'accent')}, element.opacity)
    apply_stroke(shape, raw.get('stroke'))
    _name(shape, element)
    ctx.register(shape, 'shape', element)


def _draw_path(ctx: BuildContext, element: Element) -> None:
    raw = element.raw
    shape = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(element.x), emu(element.y),
                                       emu(max(element.w, 1)), emu(max(element.h, 1)))
    custom_geometry(shape, raw.get('commands') or [],
                    (element.x, element.y, max(element.w, 1), max(element.h, 1)))
    apply_fill(shape, raw.get('fill') or {'none': True}, element.opacity)
    stroke = raw.get('stroke')
    if stroke is None:
        stroke = {'color': raw.get('color') or 'accent', 'width': raw.get('width') or 1.5}
    apply_stroke(shape, stroke)
    _name(shape, element)
    ctx.register(shape, 'shape', element)


def _draw_arc(ctx: BuildContext, element: Element) -> None:
    raw = element.raw
    thickness = float(raw.get('thickness') or 18)
    start = float(raw.get('startDeg') or -90)
    sweep = float(raw.get('sweepDeg') or 270)
    rx = element.w / 2.0
    ry = element.h / 2.0
    shape = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(element.x), emu(element.y),
                                       emu(max(element.w, 1)), emu(max(element.h, 1)))
    commands = (pie_wedge_path(element.cx, element.cy, rx, ry, start, sweep)
                if raw.get('wedge') else
                arc_ring_path(element.cx, element.cy, rx, ry, start, sweep, thickness))
    custom_geometry(shape, commands, (element.x, element.y, max(element.w, 1), max(element.h, 1)))
    apply_fill(shape, raw.get('fill') or {'color': raw.get('color') or 'accent'}, element.opacity)
    apply_stroke(shape, raw.get('stroke'))
    _name(shape, element)
    ctx.register(shape, 'shape', element)


def _draw_ring(ctx: BuildContext, element: Element) -> None:
    """A true circle outline of constant visual weight at any diameter.

    Drawn as a stroked ellipse, not as an annular sector: a 1px ring around a 900px
    disc is one DrawingML line, whereas the sector path would carry ~180 vertices and
    still render with a visible seam where the path closes.
    """
    raw = element.raw
    shape = ctx.slide.shapes.add_shape(MSO_SHAPE.OVAL, emu(element.x), emu(element.y),
                                       emu(max(element.w, 1)), emu(max(element.h, 1)))
    apply_fill(shape, {'none': True}, element.opacity)
    apply_stroke(shape, {
        'color': raw.get('color') or 'muted',
        'width': float(raw.get('thickness') or 1.5),
        'opacity': float(raw.get('opacity') or 100),
        'dash': raw.get('dash'),
    })
    _name(shape, element)
    ctx.register(shape, 'shape', element)


def _draw_frame(ctx: BuildContext, element: Element) -> None:
    raw = element.raw
    x0, y0, x1, y1 = element.bounds()
    w = float(raw.get('weight') or 1.2)
    colour = raw.get('color') or 'muted'
    sides = raw.get('sides') or ['top', 'bottom', 'left', 'right']
    if 'top' in sides:
        shape = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(x0), emu(y0), emu(x1 - x0), emu(w))
        apply_fill(shape, {'color': colour}, element.opacity)
        apply_stroke(shape, None)
        ctx.register(shape, 'shape', element)
    if 'bottom' in sides:
        shape = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(x0), emu(y1 - w), emu(x1 - x0), emu(w))
        apply_fill(shape, {'color': colour}, element.opacity)
        apply_stroke(shape, None)
        ctx.register(shape, 'shape', element)
    if 'left' in sides:
        shape = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(x0), emu(y0), emu(w), emu(y1 - y0))
        apply_fill(shape, {'color': colour}, element.opacity)
        apply_stroke(shape, None)
        ctx.register(shape, 'shape', element)
    if 'right' in sides:
        shape = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(x1 - w), emu(y0), emu(w), emu(y1 - y0))
        apply_fill(shape, {'color': colour}, element.opacity)
        apply_stroke(shape, None)
        ctx.register(shape, 'shape', element)


def _draw_text(ctx: BuildContext, element: Element) -> None:
    raw = dict(element.raw)
    if raw.get('anchor') is None and element.kind == 'number':
        raw['anchor'] = 'bottom'
    box = ctx.slide.shapes.add_textbox(emu(element.x), emu(element.y),
                                       emu(max(element.w, 1)), emu(max(element.h, 1)))
    _name(box, element)
    # geometry-aware text: rotation must pivot on the box centre
    if element.rotation:
        box.rotation = element.rotation
    if element.opacity < 99.95:
        _text_alpha(box, element.opacity)
    # Type filled with a photograph: the relationship has to exist on the slide
    # part before the run properties can reference it.
    fill = raw.get('fill')
    if isinstance(fill, dict) and fill.get('image'):
        source = str(fill['image'])
        if not os.path.isabs(source):
            source = os.path.normpath(os.path.join(
                ctx.page.raw.get('_base') or '', source))
        if os.path.exists(source):
            _part, rid = ctx.slide.part.get_or_add_image_part(source)
            raw['_fillRid'] = rid
        else:
            raw.pop('fill', None)
    write_text(box, raw, ctx.dna)
    ctx.register(box, 'text', element)


def _text_alpha(box, opacity: float) -> None:
    body = box._element.find(qn('p:txBody'))
    if body is None:
        return
    for paragraph in body.findall(qn('a:p')):
        for run in paragraph.findall(qn('a:r')):
            rPr = run.find(qn('a:rPr'))
            if rPr is None:
                continue
            fill = rPr.find(qn('a:solidFill'))
            if fill is not None:
                for clr in fill:
                    alpha = etree.SubElement(clr, qn('a:alpha'))
                    alpha.set('val', str(int(round(opacity * 1000))))


def _draw_number(ctx: BuildContext, element: Element) -> None:
    _draw_text(ctx, element)


def _draw_image(ctx: BuildContext, element: Element) -> None:
    raw = element.raw
    source = raw.get('_resolved_src') or raw.get('src') or raw.get('path')
    if not source or not os.path.exists(str(source)):
        raise FileNotFoundError(f'image missing: {source}')
    mask = str(raw.get('mask') or 'rect').lower()
    if mask in ('rect', 'none', ''):
        picture = ctx.slide.shapes.add_picture(
            str(source), emu(element.x), emu(element.y),
            emu(max(element.w, 1)), emu(max(element.h, 1)))
        crop = dict(_crop_rect(str(source), element.w, element.h))
        # **`crop` has two legal spellings, and this reader only knew one.**
        #
        # `imageplan.CROP_MODES` names a *crop mode* as a string (`cover`, `slice`, `plate`,
        # `bleed`, …) and `imageplan.plan()` writes that string into its record; `audit`'s
        # `cropped_on_purpose` tests it for truth. So `{"crop": "cover"}` is a value an
        # author can reasonably write — and the builder did `(raw.get('crop') or {}).items()`
        # on it, which is an `AttributeError` at render time, after `propose` had already
        # passed. That is the worst shape of a defect: the cheap half of the loop says the
        # page is fine and the expensive half crashes with a Python type name.
        #
        # The two meanings are genuinely different, so both are honoured rather than one
        # being reinterpreted: a **dict** shifts the crop rectangle per side (what this
        # line was written for), and a **string** names a *fit mode* — `cover` means fill
        # the box and let the overflow be cropped, which is `_crop_rect`'s own default, so
        # the string needs no further work. Anything else is ignored rather than crashing.
        declared_crop = raw.get('crop')
        if isinstance(declared_crop, dict):
            for side, value in declared_crop.items():
                if side in ('l', 't', 'r', 'b'):
                    crop[side] = crop.get(side, 0.0) + float(value)
        picture.crop_left = crop.get('l', 0.0)
        picture.crop_right = crop.get('r', 0.0)
        picture.crop_top = crop.get('t', 0.0)
        picture.crop_bottom = crop.get('b', 0.0)
        if element.rotation:
            picture.rotation = element.rotation
        picture_alpha(picture, element.opacity)
        picture_effect(picture, raw.get('effect'))
        _name(picture, element)
        ctx.register(picture, 'picture', element)
        return

    # masked picture: a native shape carrying a blipFill, so the crop mask and
    # the box geometry both stay editable
    preset = {'ellipse': MSO_SHAPE.OVAL, 'circle': MSO_SHAPE.OVAL,
              'roundRect': MSO_SHAPE.ROUNDED_RECTANGLE, 'arch': MSO_SHAPE.ROUND_2_SAME_RECTANGLE}
    shape_type = preset.get(mask, MSO_SHAPE.RECTANGLE)
    shape = ctx.slide.shapes.add_shape(shape_type, emu(element.x), emu(element.y),
                                       emu(max(element.w, 1)), emu(max(element.h, 1)))
    if mask in ('roundRect', 'arch'):
        adjust(shape, 'adj', float(raw.get('radius') or 0.08))
    image_part, rId = ctx.slide.part.get_or_add_image_part(str(source))
    fill = etree.Element(qn('a:blipFill'))
    fill.set('rotWithShape', '1')
    blip = etree.SubElement(fill, qn('a:blip'))
    blip.set(qn('r:embed'), rId)
    if raw.get('effect') == 'grayscale':
        etree.SubElement(blip, qn('a:grayscl'))
    elif isinstance(raw.get('effect'), str) and raw['effect'].startswith('duotone'):
        parts = raw['effect'].split(':')
        duo = etree.SubElement(blip, qn('a:duotone'))
        duo.append(srgb(parts[1] if len(parts) > 1 else '#000000'))
        duo.append(srgb(parts[2] if len(parts) > 2 else '#ffffff'))
    if element.opacity < 99.95:
        mod = etree.SubElement(blip, qn('a:alphaModFix'))
        mod.set('amt', str(int(round(element.opacity * 1000))))
    src_rect = etree.SubElement(fill, qn('a:srcRect'))
    crop = _crop_rect(str(source), element.w, element.h)
    for side, value in crop.items():
        if value:
            src_rect.set(side, str(int(round(value * 100000))))
    stretch = etree.SubElement(fill, qn('a:stretch'))
    etree.SubElement(stretch, qn('a:fillRect'))
    spPr = shape._element.spPr
    replace_fill(spPr, fill)
    if raw.get('stroke'):
        apply_stroke(shape, raw['stroke'])
    else:
        apply_stroke(shape, None)
    if element.rotation:
        shape.rotation = element.rotation
    _name(shape, element)
    ctx.register(shape, 'picture-mask', element)


def _draw_data(ctx: BuildContext, element: Element) -> None:
    draw_data(ctx, element)


def _draw_group(ctx: BuildContext, element: Element) -> None:
    for child in element.children:
        render_element(ctx, child)


def _draw_spacer(ctx: BuildContext, element: Element) -> None:
    return


def _name(shape, element: Element) -> None:
    if element.name:
        try:
            shape.name = element.name
        except Exception:
            pass
    elif element.kind:
        try:
            shape.name = f'{element.kind}-{element.index + 1:02d}'
        except Exception:
            pass
    _stamp_figure(shape, element)


# **`figureId` has to reach the file, or no criterion can read it there.**
#
# R23's `deckcriteria` was told to count "the page's protagonist drawing" from the pptx
# and it had to guess from geometry, because `figureId` — the one fact that says "this
# shape was emitted by the figure renderer" — existed only in the spec's layer dicts and
# was dropped at write time. The guess is what produced D3: the cover's nine hand-written
# rules became a `bar`, the cover entered the grammar population, and `bar` went from 3
# occurrences to 4.
#
# So the identity travels with the shape. It goes in `descr` (the shape's description
# field, which PowerPoint shows in the selection pane) rather than in `name`, because
# `name` is already load-bearing in four places — `layout.find` addresses elements by it,
# `example-echo` compares devices through it, the audit's figure attribution reads it —
# and a name that suddenly carries an identity suffix would be read as a different
# drawing by all four. `descr` was unused, and it is the one attribute that is *data
# about* the shape rather than part of how the engine addresses it.
FIGURE_STAMP = 'pptc-figure:'


def _stamp_figure(shape, element: Element) -> None:
    raw = element.raw or {}
    figure = str(raw.get('figureId') or '').strip()
    if not figure:
        return
    cNvPr = _cnvpr(shape)
    if cNvPr is None:
        return
    # A mark is a mark: the figure id says which drawing the shape belongs to, the
    # `markIndex` says the shape *carries a value*. Both travel, because "the page's
    # protagonist grammar" is a question about marks, and a scale axis is a layer of the
    # same figure that carries no value.
    mark = raw.get('markIndex')
    value = f'{FIGURE_STAMP}{figure}'
    if mark is not None:
        value = f'{value};mark={int(mark)}'
    try:
        cNvPr.set('descr', value)
    except Exception:
        pass


def _cnvpr(shape):
    """The `p:cNvPr` element of any shape-like object, whatever its wrapper is named.

    A table, a picture, a connector and an autoshape each spell their non-visual
    properties differently (`p:nvSpPr` / `p:nvPicPr` / `p:nvCxnSpPr`), so the property
    path `shape._element._nvXxPr` only works for one family at a time. Walking to the
    first `cNvPr` finds the one that exists.
    """
    node = getattr(shape, '_element', None)
    if node is None:
        return None
    for child in node:
        for grandchild in child:
            tag = str(getattr(grandchild, 'tag', ''))
            if tag.endswith('}cNvPr') or tag == 'cNvPr':
                return grandchild
    return None


RENDERERS = {
    'rect': _draw_rect,
    'ellipse': _draw_ellipse,
    'line': _draw_line,
    'rule': _draw_rule,
    'polygon': _draw_polygon,
    'path': _draw_path,
    'arc': _draw_arc,
    'ring': _draw_ring,
    'frame': _draw_frame,
    'text': _draw_text,
    'number': _draw_number,
    'image': _draw_image,
    'data': _draw_data,
    'group': _draw_group,
    'spacer': _draw_spacer,
}


def render_element(ctx: BuildContext, element: Element) -> None:
    renderer = RENDERERS.get(element.kind)
    if renderer is None:
        raise ValueError(f'no renderer for kind "{element.kind}"')
    renderer(ctx, element)


def _blank_layout(prs):
    for layout in prs.slide_layouts:
        if layout.name.lower() in ('blank', 'leer', 'vide', '空白'):
            return layout
    return prs.slide_layouts[6] if len(prs.slide_layouts) > 6 else prs.slide_layouts[0]


def build(spec: Spec | dict | str, out_path: str, *, base_dir: str | None = None) -> dict:
    """Write ``out_path`` and return a build report."""
    if not isinstance(spec, Spec):
        spec = load_spec(spec, base_dir)
    prs = Presentation()
    prs.slide_width = Emu(int(round(CANVAS_W * EMU_PER_PX)))
    prs.slide_height = Emu(int(round(CANVAS_H * EMU_PER_PX)))
    blank = _blank_layout(prs)

    from .common import parse_color
    theme_colour, _ = parse_color(spec.dna.background)
    report = {'deck': os.path.abspath(out_path), 'slides': [], 'warnings': []}

    for page in spec.pages:
        page.raw.setdefault('_base', spec.base_dir)
        measurements = resolve_page(page, spec.dna)
        slide = prs.slides.add_slide(blank)
        ctx = BuildContext(slide, spec.dna, page, measurements)
        _apply_background(ctx, page)
        for element in page.elements:
            render_element(ctx, element)
        if page.notes:
            slide.notes_slide.notes_text_frame.text = page.notes
        if page.transition:
            _set_transition(slide, page.transition)
        if page.enter_spec:
            _apply_entrance(ctx, page, slide)
        report['slides'].append({
            'id': page.label(),
            'role': page.role,
            'shapes': len(ctx.registry),
            'elements': len(page.elements),
            'entrances': sum(1 for row in ctx.registry if row.get('entered')),
        })

    prs.save(out_path)
    report['bytes'] = os.path.getsize(out_path)
    report['warnings'].extend(validate_drawingml(out_path))
    return report


_STROKE_PRESETS = {'solid', 'dot', 'dash', 'lgDash', 'dashDot', 'lgDashDot',
                   'lgDashDotDot', 'sysDash', 'sysDot', 'sysDashDot', 'sysDashDotDot'}


def validate_drawingml(path: str) -> list[str]:
    """Structural check on the saved package.

    PowerPoint's own error for a malformed path is "the file or directory is
    corrupted", with no indication of which slide or which element. That is a
    miserable way to discover a missing ``y`` attribute, so the geometry grammar
    is checked here — before rendering, before delivery.
    """
    import zipfile

    problems: list[str] = []
    try:
        with zipfile.ZipFile(path) as package:
            for name in package.namelist():
                if not (name.startswith('ppt/slides/slide') and name.endswith('.xml')):
                    continue
                root = etree.fromstring(package.read(name))
                for node in root.iter():
                    tag = node.tag
                    if tag == qn('a:cubicBezTo') and len(node) != 3:
                        problems.append(f'{name}: cubicBezTo must hold 3 points, has {len(node)}')
                    elif tag == qn('a:quadBezTo') and len(node) != 2:
                        problems.append(f'{name}: quadBezTo must hold 2 points, has {len(node)}')
                    elif tag == qn('a:pt'):
                        missing = [side for side in ('x', 'y') if node.get(side) is None]
                        if missing:
                            problems.append(f'{name}: <a:pt> missing {" and ".join(missing)}')
                    # **枚举属性必须真的落在枚举里。** `a:prstDash/@val` 只接受预设名，
                    # 早先有人把 `[9, 7]` 这种列表 `str()` 进去，存档里写着
                    # `val="[9, 7]"`：LibreOffice 照画，PowerPoint 打开报「内容有问题」
                    # 并**静默删掉那条线**。本地看图永远发现不了，只有用户会撞上。
                    elif tag == qn('a:prstDash'):
                        value = node.get('val')
                        if value not in _STROKE_PRESETS:
                            problems.append(f'{name}: prstDash val="{value}" 不是预设名')
                    # 图片裁切必须是百分比且 l+r、t+b 不超过 100%
                    elif tag == qn('a:srcRect'):
                        numbers = {}
                        for side in ('l', 't', 'r', 'b'):
                            raw = node.get(side)
                            if raw is None:
                                continue
                            try:
                                numbers[side] = int(raw)
                            except ValueError:
                                problems.append(f'{name}: srcRect {side}="{raw}" 不是整数')
                        if any(value < 0 for value in numbers.values()):
                            problems.append(f'{name}: srcRect 有负值 {numbers}')
                        if numbers.get('l', 0) + numbers.get('r', 0) > 100000:
                            problems.append(f'{name}: srcRect 左右合计超过 100% {numbers}')
                        if numbers.get('t', 0) + numbers.get('b', 0) > 100000:
                            problems.append(f'{name}: srcRect 上下合计超过 100% {numbers}')
                    elif tag == qn('a:rPr'):
                        for attribute in ('sz', 'kern', 'spc'):
                            raw = node.get(attribute)
                            if raw is None:
                                continue
                            try:
                                int(raw)
                            except ValueError:
                                problems.append(f'{name}: rPr {attribute}="{raw}" 不是整数')
    except Exception as error:
        problems.append(f'package could not be verified: {error}')
    return problems[:20]


def _apply_entrance(ctx: BuildContext, page: Page, slide) -> None:
    """Turn a page's `enter_spec` into a real `p:timing` tree.

    **排序规则只有一条，而且是可解释的：**作者写了 `at` 就按 `at`，没写就按这一层
    在页面上的垂直位置（从上到下），同高时按 x。这不是替作者决定节奏——页面本来就是
    从上往下读的，一个默认顺序和读者的眼睛一致，是这里唯一诚实的默认值。

    一条做不到的事要说出来：`enter_spec` 里的元素名如果在 `ctx.registry` 里找不到，
    说明那一层的 renderer 没有登记（`data` / `group` 里面的子层就是这样），
    **它会被跳过并且记在页上**。静默少演一个元素，作者永远发现不了。
    """
    by_name: dict[str, dict] = {}
    for row in ctx.registry:
        if row.get('element'):
            by_name.setdefault(row['element'], row)

    ordered: list[dict] = []
    missing: list[str] = []
    for spec in page.enter_spec:
        row = by_name.get(spec['element'])
        if row is None or not row.get('shape_id'):
            missing.append(spec['element'])
            continue
        ordered.append({'id': row['shape_id'], 'effect': spec['effect'],
                        'at': spec.get('at'), 'name': spec['element'], 'row': row})

    if missing:
        page.enter_unchecked = [{'element': name,
                                 'why': '这一层没有作为一个独立的形状落到页上'
                                        '（组内子层或未登记的类型），无法单独计时'}
                                for name in missing]

    if not ordered:
        return

    # Authors who named an order get it; everyone else gets reading order.
    explicit = [row for row in ordered if row['at'] is not None]
    if explicit:
        ordered.sort(key=lambda row: (row['at'] if row['at'] is not None else 10 ** 6))
    else:
        positions = {}
        for element in page.elements:
            positions[element.label()] = (element.y, element.x)
        ordered.sort(key=lambda row: positions.get(row['name'], (10 ** 6, 10 ** 6)))
        # **No `at` given: cluster by band, so a step is a group of things that belong
        # together, not one thing.** One click per element would mean a presenter who
        # has to press 22 times to build one page, which is worse than no animation.
        # The bands come from the largest vertical gaps on the page; whatever sits
        # inside one gap is one step.
        ordered = _assign_steps_by_band(ordered, page)

    written = _set_entrance(slide, ordered)
    for row in ordered[:written]:
        row['row']['entered'] = row['effect']


def _assign_steps_by_band(ordered: list[dict], page: Page) -> list[dict]:
    """Give each reveal a step number, where a step is a band of the page.

    **Why a band and not one element.** A page built of 22 layers, each on its own
    click, asks the presenter to press 22 times. That is not pacing, it is a queue. The
    real rhythm of a page is three or four moves: the claim lands, then the evidence
    lands, then the axis lands.

    Bands come from the largest vertical gaps: sort by y, then cut at the biggest
    gaps up to `_MAX_STEPS`. Whatever sits inside one band shares a step and therefore
    appears together. Position decides this, so the tool never needs to know what the
    content means — and the author who wants a different grouping writes `at`.
    """
    if not ordered:
        return ordered

    positions = {}
    for element in page.elements:
        positions[element.label()] = (element.y + element.h / 2.0)

    rows = sorted(ordered, key=lambda row: positions.get(row['name'], 10 ** 6))
    if len(rows) <= _MAX_STEPS:
        for index, row in enumerate(rows):
            row['at'] = index + 1
        return rows

    cuts = []
    for index in range(1, len(rows)):
        gap = positions.get(rows[index]['name'], 0) - positions.get(rows[index - 1]['name'], 0)
        cuts.append((gap, index))
    cuts.sort(reverse=True)
    chosen = sorted(index for _, index in cuts[: _MAX_STEPS - 1])

    step, start = 1, 0
    for cut in chosen + [len(rows)]:
        for row in rows[start:cut]:
            row['at'] = step
        step += 1
        start = cut
    return rows


def _set_transition(slide, mode: str) -> None:
    mapping = {
        'fade': 'fade', 'push': 'push', 'wipe': 'wipe', 'cover': 'cover',
        'zoom': 'zoom', 'morph': 'morph', 'none': 'nil',
    }
    kind = mapping.get(mode.lower())
    if not kind or kind == 'nil':
        return
    xml = slide._element
    for old in xml.findall(qn('p:transition')):
        xml.remove(old)
    transition = etree.SubElement(xml, qn('p:transition'))
    transition.set('spd', 'med')
    child = etree.SubElement(transition, qn(f'p:{kind}'))
    if kind == 'push':
        child.set('dir', 'u')


# ------------------------------------------------------- entrance animation --
#
# `p:timing` 一直是这个引擎里的一处空白：切页有（`p:transition`），逐元素入场没有。
# 讲一本 12 页的册子时，读者看不到"这一页是怎么长出来的"，而那正是口头汇报和发出去
# 的 PDF 之间唯一真正的差别。
#
# **这一节不是照文档写的，是照 PowerPoint 自己的输出抄的。** 我第一版凭记忆拼了
# `p:par` / `p:cTn` / `p:anim`，PowerPoint 直接判「文件或目录损坏且无法读取」
# （0x80070570）。于是反过来做：用 COM 让 PowerPoint 给同一个形状加七种入场效果，
# 逐个存盘，读它写出来的 `p:timing`，再照抄。三处凭记忆写不出来的地方：
#
#   1. 每个 `p:cTn` 都要有 `p:stCondLst`，哪怕是空的 `delay="0"`；
#   2. 入场效果前面必须有一条 `p:set` 把 `style.visibility` 置成 `visible`——
#      没有它元素一开始就是可见的，动画播的是"已经在那儿的字淡了一下"；
#   3. `p:anim` **一个节点只管一个属性**。把 `ppt_x` 和 `ppt_y` 塞进同一条
#      `p:attrNameLst` 并排两个 `p:strVal`，PowerPoint 不认，整页判损坏。
#
# 第四个坑是"看起来能打开、其实没动画"：`fade` 那种只写 `p:animEffect` 的版本
# PowerPoint 能打开，但 `TimeLine.MainSequence.Count` 是 0——界面里没有这一条，
# 播的时候也不动。**所以"文件没坏"不等于"动画在"。**
#
# **为什么不是效果菜单。** 作者该回答的是"这东西凭什么在这个时刻出现"，不是挑效果。
# 词表只有五个（`scene.ENTER_EFFECTS`），每个都对应 PowerPoint 的一个真实预设：
#
#     effect  presetID  界面名   实际做的事
#     rise    47        上浮     淡入 + 从下方 10% 就位
#     fade    10        淡入     只淡入，不位移
#     wipe    22        擦除     从左向右擦开
#     grow    6         缩放     从 0 放大（preset 6 = 进入缩放）
#
# **`none` 不是"少用一个效果"，是这份词表里最重要的一项。** 没有它，家具（页脚、
# 页码、来源行）要么跟着飞进来，要么整页都不敢动。讲稿里家具必须先在那儿。
#
# 顺序默认按 y 坐标（从上到下）排，与页面上读的顺序一致。作者写 `at` 就按 `at`。
# **这不是"默认版式"**：默认版式决定长什么样；这个只决定已经画好的东西按什么顺序被看见。
_ENTER_PRESETS = {
    'rise': 47,
    'fade': 10,
    'wipe': 22,
    'grow': 6,
}

_ENTER_DURATION_MS = 500      # 一个元素就位用的时间
_ENTER_GAP_MS = 0             # 相邻两次就位之间的间隔（PowerPoint 用 par 串行，不需要额外间隔）

# 一页最多几个动作。**这是"一页讲几下"的上限，不是美学偏好。**
# 四次以上，讲的人开始数点击、听的人开始等；两次以下，页面没有逐步长出来的过程。
# 作者写 `at` 就完全不受这个限制——他明确指定了，那是他的判断。
_MAX_STEPS = 4


def _shape_id(shape) -> str:
    """PowerPoint's own id for a shape — the only handle `p:timing` can point at."""
    node = shape._element
    for tag in ('p:nvSpPr', 'p:nvPicPr', 'p:nvCxnSpPr', 'p:nvGrpSpPr'):
        found = node.find(qn(tag))
        if found is not None:
            c_nv = found.find(qn('p:cNvPr'))
            if c_nv is not None:
                return c_nv.get('id', '')
    return ''


def _tn(parent, tag: str, **attrs) -> etree._Element:
    node = etree.SubElement(parent, qn(tag))
    for key, value in attrs.items():
        node.set(key, str(value))
    return node


def _st_cond(parent, delay: str) -> None:
    """`p:stCondLst` with one delay. PowerPoint writes this on **every** `p:cTn`."""
    lst = _tn(parent, 'p:stCondLst')
    _tn(lst, 'p:cond', delay=delay)


def _target(parent, shape_id: str) -> None:
    tgt = _tn(parent, 'p:tgtEl')
    _tn(tgt, 'p:spTgt', spid=shape_id)


def _set_entrance(slide, plan: list[dict]) -> int:
    """Write a `p:timing` tree that reveals `plan` in order. Returns how many were written.

    `plan` is `[{id, effect}]` — shape ids, already ordered.

    Structure, copied from what PowerPoint writes for a single entrance effect:

        p:timing
          p:tnLst
            p:par > p:cTn(tmRoot)
              p:seq > p:cTn(mainSeq)
                p:par > p:cTn(click group, delay=indefinite)
                  p:par > p:cTn(delay=0)
                    p:par > p:cTn(clickEffect, presetID=…)
                      p:set style.visibility
                      p:animEffect / p:anim …
              p:prevCondLst / p:nextCondLst
          p:bldLst
    """
    if not plan:
        return 0

    xml = slide._element
    for old in xml.findall(qn('p:timing')):
        xml.remove(old)

    timing = _tn(xml, 'p:timing')
    tn_lst = _tn(timing, 'p:tnLst')
    root_par = _tn(tn_lst, 'p:par')
    root_ctn = _tn(root_par, 'p:cTn', id='1', dur='indefinite',
                   restart='never', nodeType='tmRoot')
    root_children = _tn(root_ctn, 'p:childTnLst')
    seq = _tn(root_children, 'p:seq', concurrent='1', nextAc='seek')

    seq_ctn = _tn(seq, 'p:cTn', id='2', dur='indefinite', nodeType='mainSeq')
    seq_children = _tn(seq_ctn, 'p:childTnLst')

    node_id = 3
    # **同一个 `at` 的东西要一起出现，不是一件一件来。**
    #
    # 一次点击让 22 层各自淡入，等于 22 次点击——那比没有动画更糟：讲的人得按 22 下，
    # 听的人等 22 次。真实的一页是"先落那句话，再落那组证据"：一句话是一个动作，
    # 一组六格证据是另一个动作，它们内部同时出现。
    #
    # 所以 `plan` 先按 step 分组，一组一个点击：外层 `p:par` 等讲者，内层
    # `p:par concurrent="1"` 把这一组的所有效果并列放进去，它们就同时播。
    for step, items in _group_by_step(plan):
        outer = _tn(seq_children, 'p:par')
        outer_ctn = _tn(outer, 'p:cTn', id=str(node_id), fill='hold')
        node_id += 1
        _st_cond(outer_ctn, 'indefinite')
        outer_children = _tn(outer_ctn, 'p:childTnLst')

        inner = _tn(outer_children, 'p:par')
        inner_ctn = _tn(inner, 'p:cTn', id=str(node_id), fill='hold')
        node_id += 1
        _st_cond(inner_ctn, '0')
        inner_children = _tn(inner_ctn, 'p:childTnLst')

        # **同一步的多个效果并列，靠 `nodeType` 区分，不靠外面再套一层。**
        #
        # 我先后试了两种自造写法，PowerPoint 都判文件损坏：套一层
        # `p:par concurrent="1"`（那个属性不在 schema 里），和直接并列（并列是**串行**
        # 的——`steps=23`，等于每个元素一次点击）。
        #
        # 真正对的做法是从 PowerPoint 自己生成的"与上一动画同时"里读出来的：
        # **第一步是 `nodeType="clickEffect"`，同一组里后续的改成 `nodeType="withEffect"`，
        # 并且去掉了外面那层 `p:par`。** 三个节点并列在同一个 `p:childTnLst`，
        # 讲者按一次，它们一起动。
        first = True
        for item in items:
            node_id = _emit_effect(inner_children, item, node_id,
                                   'clickEffect' if first else 'withEffect')
            first = False

    # The presenter's controls. Without these the sequence cannot be advanced, and
    # PowerPoint writes both lists itself on every animated slide.
    prev = _tn(seq, 'p:prevCondLst')
    prev_cond = _tn(prev, 'p:cond', evt='onPrev', delay='0')
    prev_tgt = _tn(prev_cond, 'p:tgtEl')
    _tn(prev_tgt, 'p:sldTgt')

    nxt = _tn(seq, 'p:nextCondLst')
    nxt_cond = _tn(nxt, 'p:cond', evt='onNext', delay='0')
    nxt_tgt = _tn(nxt_cond, 'p:tgtEl')
    _tn(nxt_tgt, 'p:sldTgt')

    bld_lst = _tn(timing, 'p:bldLst')
    for item in plan:
        _tn(bld_lst, 'p:bldP', spid=item['id'], grpId='0')

    return len(plan)


def _group_by_step(plan: list[dict]):
    """把 plan 按 `at`（步骤号）分组，保持出现次序。

    没写 `at` 的元素各自一步。写了的按号合并——同号就是"同一口气出来"。
    """
    groups: list[tuple] = []
    for position, item in enumerate(plan):
        step = item.get('at')
        key = ('at', step) if step is not None else ('each', position)
        if groups and groups[-1][0] == key:
            groups[-1][1].append(item)
        else:
            groups.append((key, [item]))
    # 有 at 的按 at 排，没写的保持原次序（原次序已经是阅读顺序）
    groups.sort(key=lambda pair: (pair[0][0] != 'at', pair[0][1]))
    return groups


def _emit_effect(parent, item, node_id, node_type: str = 'clickEffect') -> int:
    """Write one entrance effect and return the next free node id.

    `node_type` is `'clickEffect'` for the first effect of a step and `'withEffect'`
    for the rest — that is exactly how PowerPoint expresses "start with previous", and
    it is the only thing that makes one click reveal a whole group.
    """
    preset_id = _ENTER_PRESETS[item['effect']]
    effect = _tn(parent, 'p:par')
    effect_ctn = _tn(effect, 'p:cTn',
                     id=str(node_id), presetID=str(preset_id), presetClass='entr',
                     presetSubtype='0', fill='hold', grpId='0',
                     nodeType=node_type)
    node_id += 1
    _st_cond(effect_ctn, '0')
    effect_children = _tn(effect_ctn, 'p:childTnLst')

    # 1. Make it visible. Without this the entrance animates something the reader
    #    could already see, which is not an entrance.
    set_el = _tn(effect_children, 'p:set')
    behaviour = _tn(set_el, 'p:cBhvr')
    bhvr_ctn = _tn(behaviour, 'p:cTn', id=str(node_id), dur='1', fill='hold')
    node_id += 1
    _st_cond(bhvr_ctn, '0')
    _target(behaviour, item['id'])
    names = _tn(behaviour, 'p:attrNameLst')
    _tn(names, 'p:attrName').text = 'style.visibility'
    to_el = _tn(set_el, 'p:to')
    _tn(to_el, 'p:strVal', val='visible')

    # 2. The visible effect itself.
    if item['effect'] in ('fade', 'wipe'):
        _entrance_effect(effect_children, item, node_id,
                         'fade' if item['effect'] == 'fade' else 'wipe(left)')
        node_id += 1
    elif item['effect'] == 'rise':
        _entrance_effect(effect_children, item, node_id, 'fade')
        node_id += 1
        # One `p:anim` per axis. PowerPoint writes x as a no-op and moves y;
        # copying that exactly is what keeps the file openable.
        _entrance_anim(effect_children, item, node_id, 'ppt_x', '#ppt_x', '#ppt_x')
        node_id += 1
        _entrance_anim(effect_children, item, node_id, 'ppt_y', '#ppt_y+.03', '#ppt_y')
        node_id += 1
    elif item['effect'] == 'grow':
        # `grow` is PowerPoint's 缩放 entrance: preset 23 with subtype 16, and the
        # work is done by animating `ppt_w` / `ppt_h` from 0 to their own value.
        # **There is no `p:animScale` in an entrance effect** — I wrote one first and
        # PowerPoint judged the file corrupt.
        effect_ctn.set('presetID', '23')
        effect_ctn.set('presetSubtype', '16')
        _entrance_effect(effect_children, item, node_id, 'fade')
        node_id += 1
        _entrance_anim(effect_children, item, node_id, 'ppt_w', '0', '#ppt_w')
        node_id += 1
        _entrance_anim(effect_children, item, node_id, 'ppt_h', '0', '#ppt_h')
        node_id += 1

    return node_id



def _entrance_effect(parent, item, node_id, filter_name):
    anim = _tn(parent, 'p:animEffect', transition='in', filter=filter_name)
    behaviour = _tn(anim, 'p:cBhvr')
    _tn(behaviour, 'p:cTn', id=str(node_id), dur=str(_ENTER_DURATION_MS))
    _target(behaviour, item['id'])


def _entrance_anim(parent, item, node_id, attr, start, end):
    """One `p:anim` for **one** attribute.

    `start` and `end` are either a plain number or a `#property` reference, and
    PowerPoint expects different child elements for the two: a literal goes in
    `p:fltVal`, a reference goes in `p:strVal`. Writing a literal into `p:strVal`
    (`val="0"`) makes PowerPoint read it as the *string* rather than the number and
    the file fails to open — that was the second corruption.
    """
    anim = _tn(parent, 'p:anim', calcmode='lin', valueType='num')
    behaviour = _tn(anim, 'p:cBhvr')
    _tn(behaviour, 'p:cTn', id=str(node_id), dur=str(_ENTER_DURATION_MS), fill='hold')
    _target(behaviour, item['id'])
    names = _tn(behaviour, 'p:attrNameLst')
    _tn(names, 'p:attrName').text = attr
    tav_lst = _tn(anim, 'p:tavLst')
    for tm, value in (('0', start), ('100000', end)):
        tav = _tn(tav_lst, 'p:tav', tm=tm)
        val = _tn(tav, 'p:val')
        if isinstance(value, str) and value.startswith('#'):
            _tn(val, 'p:strVal', val=value)
        else:
            _tn(val, 'p:fltVal', val=value)

