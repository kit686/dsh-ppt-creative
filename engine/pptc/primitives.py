"""Shape primitives: geometry, strokes, and the raw XML PowerPoint needs.

Everything here takes *design units* and emits DrawingML.  The notable piece is
``custom_geometry``: it turns an authoring command list (absolute design
coordinates, cubic/quadratic curves, caternary-free arcs) into a ``custGeom``
with a normalised path space, so a path authored against a 1280x720 canvas can
be scaled, rotated and recoloured like any native shape — and stays editable.
"""

from __future__ import annotations

import math

from lxml import etree
from pptx.enum.shapes import MSO_SHAPE
from pptx.oxml.ns import qn
from pptx.util import Emu

from .common import emu, solid_fill_el, gradient_fill_el, no_fill_el, replace_fill, srgb

PATH_SPACE = 100000


def shape_prst(shape, prst: str) -> None:
    """Swap a preset autoshape's geometry (rect -> roundRect etc.)."""
    spPr = shape._element.spPr
    prstGeom = spPr.find(qn('a:prstGeom'))
    if prstGeom is None:
        return
    prstGeom.set('prst', prst)


def adjust(shape, name: str, value: float) -> None:
    """Set an autoshape adjustment handle (e.g. roundRect corner radius)."""
    spPr = shape._element.spPr
    prstGeom = spPr.find(qn('a:prstGeom'))
    if prstGeom is None:
        return
    av_lst = prstGeom.find(qn('a:avLst'))
    if av_lst is None:
        av_lst = etree.SubElement(prstGeom, qn('a:avLst'))
    for gd in av_lst.findall(qn('a:gd')):
        if gd.get('name') == name:
            gd.set('fmla', f'val {int(round(value * 100000))}')
            return
    gd = etree.SubElement(av_lst, qn('a:gd'))
    gd.set('name', name)
    gd.set('fmla', f'val {int(round(value * 100000))}')


# ------------------------------------------------------------- custGeom ----



def custom_geometry(shape, commands: list[dict], box) -> None:
    """Replace the shape geometry with an authored path.

    ``commands`` use absolute design coordinates; ``box`` is (x, y, w, h) of the
    shape, used to normalise them into path space.
    """
    x0, y0, w, h = box
    w = max(w, 1e-6)
    h = max(h, 1e-6)

    def nx(value) -> float:
        return (float(value) - x0) / w

    def ny(value) -> float:
        return (float(value) - y0) / h

    spPr = shape._element.spPr
    for tag in ('a:prstGeom', 'a:custGeom'):
        for el in spPr.findall(qn(tag)):
            spPr.remove(el)

    cust = etree.Element(qn('a:custGeom'))
    etree.SubElement(cust, qn('a:avLst'))
    etree.SubElement(cust, qn('a:gdLst'))
    etree.SubElement(cust, qn('a:ahLst'))
    etree.SubElement(cust, qn('a:cxnLst'))
    rect = etree.SubElement(cust, qn('a:rect'))
    for side in ('l', 't', 'r', 'b'):
        rect.set(side, '0')
    path_lst = etree.SubElement(cust, qn('a:pathLst'))
    path = etree.SubElement(path_lst, qn('a:path'))
    path.set('w', str(PATH_SPACE))
    path.set('h', str(PATH_SPACE))

    started = False
    closed = False
    pen = (0.0, 0.0)
    for command in commands or []:
        if not isinstance(command, dict):
            continue
        verb = str(command.get('cmd') or command.get('c') or '').upper()
        if verb == 'M':
            pt = etree.SubElement(path, qn('a:moveTo'))
            etree.SubElement(pt, qn('a:pt')).set('x', str(int(round(nx(command.get('x', 0)) * PATH_SPACE))))
            pt[-1].set('y', str(int(round(ny(command.get('y', 0)) * PATH_SPACE))))
            pen = (float(command.get('x', 0)), float(command.get('y', 0)))
            started = True
            closed = False
        elif verb == 'L':
            if not started:
                pt = etree.SubElement(path, qn('a:moveTo'))
                etree.SubElement(pt, qn('a:pt')).set('x', str(int(round(nx(command.get('x', 0)) * PATH_SPACE))))
                pt[-1].set('y', str(int(round(ny(command.get('y', 0)) * PATH_SPACE))))
                started = True
            else:
                pt = etree.SubElement(path, qn('a:lnTo'))
                etree.SubElement(pt, qn('a:pt')).set('x', str(int(round(nx(command.get('x', 0)) * PATH_SPACE))))
                pt[-1].set('y', str(int(round(ny(command.get('y', 0)) * PATH_SPACE))))
            pen = (float(command.get('x', 0)), float(command.get('y', 0)))
        elif verb in ('C', 'Q'):
            # DrawingML wants ONE <a:pt> per control/handle point, each with both
            # x and y. Emitting six half-populated points parses as valid XML but
            # is not valid DrawingML: PowerPoint then refuses the whole file with
            # "the file or directory is corrupted" and no further detail.
            keys = (('x1', 'y1'), ('x2', 'y2'), ('x', 'y')) if verb == 'C' \
                else (('x1', 'y1'), ('x', 'y'))
            pt = etree.SubElement(path, qn('a:cubicBezTo' if verb == 'C' else 'a:quadBezTo'))
            for key_x, key_y in keys:
                point = etree.SubElement(pt, qn('a:pt'))
                point.set('x', str(int(round(nx(command.get(key_x, 0)) * PATH_SPACE))))
                point.set('y', str(int(round(ny(command.get(key_y, 0)) * PATH_SPACE))))
            pen = (float(command.get('x', 0)), float(command.get('y', 0)))
            started = True
        elif verb == 'A':
            # arcTo: width/height of the ellipse, start angle, sweep angle (deg)
            arc = etree.SubElement(path, qn('a:arcTo'))
            arc.set('w', str(int(round(abs(float(command.get('w', 0))) / w * PATH_SPACE))))
            arc.set('h', str(int(round(abs(float(command.get('h', 0))) / h * PATH_SPACE))))
            arc.set('stAng', str(int(round(float(command.get('start', 0)) * 60000))))
            arc.set('swAng', str(int(round(float(command.get('sweep', 90)) * 60000))))
        elif verb == 'Z':
            etree.SubElement(path, qn('a:close'))
            closed = True

    # custGeom must sit before the fill element
    anchor = None
    for tag in ('a:noFill', 'a:solidFill', 'a:gradFill', 'a:blipFill', 'a:pattFill',
                'a:grpFill', 'a:ln', 'a:effectLst', 'a:effectDag', 'a:scene3d', 'a:sp3d'):
        found = spPr.find(qn(tag))
        if found is not None:
            anchor = found
            break
    if anchor is not None:
        anchor.addprevious(cust)
    else:
        spPr.append(cust)


# ---------------------------------------------------------------- stroke ---

def _sp_pr(shape):
    return shape._element.spPr


def strip_style(shape) -> None:
    """Remove the ``<p:style>`` block python-pptx adds to every autoshape.

    That block carries theme ``lnRef``/``effectRef``/``fontRef`` defaults, so a
    shape with an explicit ``noFill`` picture or a 1px rule still renders with a
    blue theme outline and a drop shadow. Deleting it leaves only what the design
    actually asked for — and makes an unfilled edge mean *no edge*.
    """
    element = shape._element
    for style in element.findall(qn('p:style')):
        element.remove(style)


def kill_effects(shape) -> None:
    """Drop theme-inherited shadow/glow so geometry reads flat and intentional."""
    spPr = _sp_pr(shape)
    for tag in ('a:effectLst', 'a:effectDag'):
        for el in spPr.findall(qn(tag)):
            spPr.remove(el)
    etree.SubElement(spPr, qn('a:effectLst'))


_DASH_PRESETS = {'solid', 'dot', 'dash', 'lgDash', 'dashDot', 'lgDashDot',
                 'lgDashDotDot', 'sysDash', 'sysDot', 'sysDashDot', 'sysDashDotDot'}


def apply_stroke(shape, stroke: dict | None) -> None:
    """stroke: {color, width, opacity, dash, cap, arrows, arrowType, join}

    Written as raw DrawingML so the child order is exactly what PowerPoint
    validates: fill first, then dash, join, caps, arrowheads.
    """
    strip_style(shape)
    spPr = _sp_pr(shape)
    for old in spPr.findall(qn('a:ln')):
        spPr.remove(old)
    if not stroke:
        ln = etree.Element(qn('a:ln'))
        ln.append(no_fill_el())
        _insert_ln(spPr, ln)
        return

    ln = etree.Element(qn('a:ln'))
    width = float(stroke.get('width') or 1.0)
    ln.set('w', str(int(round(max(0.25, width) * 9525))))
    colour = stroke.get('color')
    if colour:
        fill = etree.SubElement(ln, qn('a:solidFill'))
        fill.append(srgb(_hex(colour), stroke.get('opacity')))
    else:
        ln.append(no_fill_el())

    dash = stroke.get('dash')
    if dash and dash != 'solid':
        # **`a:prstDash/@val` 只接受预设名。** 早先直接把 `[9, 7]` 这种列表
        # `str()` 进去，写出 `val="[9, 7]"` —— PowerPoint 打开就报「发现内容有问题」，
        # 修复后把那条线整个删掉，而 LibreOffice 照画不误，所以本地看图永远看不出来。
        # 数值对改成真正的 `a:custDash`（d/sp 是相对线宽的千分比），字符串必须落在
        # 预设表里，其余一律退回默认虚线，绝不往属性里写自由文本。
        if isinstance(dash, (list, tuple)) and len(dash) == 2:
            dashes = etree.SubElement(ln, qn('a:custDash'))
            stop = etree.SubElement(dashes, qn('a:ds'))
            stop.set('d', str(int(round(max(0.1, float(dash[0])) * 100000))))
            stop.set('sp', str(int(round(max(0.1, float(dash[1])) * 100000))))
        else:
            preset = str(dash).strip()
            if preset not in _DASH_PRESETS:
                preset = 'dash'
            dash_el = etree.SubElement(ln, qn('a:prstDash'))
            dash_el.set('val', preset)
    if stroke.get('join') == 'round':
        etree.SubElement(ln, qn('a:round'))
    elif stroke.get('join') == 'bevel':
        etree.SubElement(ln, qn('a:bevel'))
    elif stroke.get('join') == 'miter':
        etree.SubElement(ln, qn('a:miter'))
    cap = stroke.get('cap')
    if cap:
        ln.set('cap', str(cap))

    arrows = stroke.get('arrows')
    if arrows in ('end', 'both', 'start'):
        kind = stroke.get('arrowType') or 'triangle'
        head = etree.SubElement(ln, qn('a:headEnd'))
        head.set('w', 'med')
        head.set('len', 'med')
        tail = etree.SubElement(ln, qn('a:tailEnd'))
        tail.set('w', 'med')
        tail.set('len', 'med')
        if arrows in ('start', 'both'):
            head.set('type', kind)
        else:
            head.set('type', 'none')
        if arrows in ('end', 'both'):
            tail.set('type', kind)
        else:
            tail.set('type', 'none')

    _insert_ln(spPr, ln)


def _insert_ln(spPr, ln) -> None:
    anchor = None
    for tag in ('a:effectLst', 'a:effectDag', 'a:scene3d', 'a:sp3d', 'a:extLst'):
        found = spPr.find(qn(tag))
        if found is not None:
            anchor = found
            break
    if anchor is not None:
        anchor.addprevious(ln)
    else:
        spPr.append(ln)


def _hex(value: str) -> str:
    text = str(value).strip().lstrip('#')
    return ('#' + text)[:7]


def apply_fill(shape, fill: dict | None, opacity: float = 100.0) -> None:
    """fill: {color}|{gradient:[stops], angle}|{none:true}

    Always strips the theme style block first: python-pptx's ``<p:style>`` would
    otherwise re-introduce a themed outline and a drop shadow on top of the fill
    the design asked for.
    """
    strip_style(shape)
    kill_effects(shape)
    spPr = shape._element.spPr
    if not fill or fill.get('none'):
        replace_fill(spPr, no_fill_el())
        return
    if 'gradient' in fill:
        stops = []
        for stop in fill.get('gradient') or []:
            if not isinstance(stop, dict):
                continue
            stops.append({
                'pos': stop.get('pos', stop.get('at', 0)),
                'color': _hex(stop.get('color', '#000000')),
                'opacity': _scale(stop.get('opacity'), opacity),
            })
        replace_fill(spPr, gradient_fill_el(stops, fill.get('angle', 90),
                                            fill.get('kind', 'linear')))
        return
    colour = fill.get('color', '#000000')
    alpha = fill.get('opacity')
    replace_fill(spPr, solid_fill_el(_hex(colour), _scale(alpha, opacity)))


def _scale(alpha, opacity):
    if alpha is None:
        return None if opacity >= 99.95 else opacity
    return float(alpha) * float(opacity) / 100.0


# ---------------------------------------------------------------- picture --

def picture_alpha(picture, opacity: float) -> None:
    """Element-level transparency for a picture (alphaModFix on the blip)."""
    if opacity >= 99.95:
        return
    blip = picture._element.blipFill.find(qn('a:blip'))
    if blip is None:
        return
    for el in blip.findall(qn('a:alphaModFix')):
        blip.remove(el)
    mod = etree.SubElement(blip, qn('a:alphaModFix'))
    mod.set('amt', str(int(round(max(0.0, min(100.0, opacity)) * 1000))))


def picture_effect(picture, effect: str | None) -> None:
    """'grayscale' | 'duotone:#111:#f4f' | None"""
    if not effect:
        return
    blip = picture._element.blipFill.find(qn('a:blip'))
    if blip is None:
        return
    if effect == 'grayscale':
        for el in blip.findall(qn('a:grayscl')):
            blip.remove(el)
        etree.SubElement(blip, qn('a:grayscl'))
    elif effect.startswith('duotone'):
        parts = effect.split(':')
        dark = _hex(parts[1]) if len(parts) > 1 else '#000000'
        light = _hex(parts[2]) if len(parts) > 2 else '#ffffff'
        for el in blip.findall(qn('a:duotone')):
            blip.remove(el)
        duo = etree.SubElement(blip, qn('a:duotone'))
        duo.append(srgb(dark))
        duo.append(srgb(light))


# -------------------------------------------------------------- freeform ---

def polygon_path(points: list[dict], box) -> list[dict]:
    commands = []
    for index, point in enumerate(points or []):
        commands.append({
            'cmd': 'M' if index == 0 else 'L',
            'x': point.get('x', 0),
            'y': point.get('y', 0),
        })
    commands.append({'cmd': 'Z'})
    return commands


def smooth_path(points: list[dict]) -> list[dict]:
    """Catmull-Rom through the given points, emitted as cubic beziers."""
    pts = [(float(p.get('x', 0)), float(p.get('y', 0))) for p in points or []
           if isinstance(p, dict)]
    if len(pts) < 2:
        return polygon_path(points, None)
    commands = [{'cmd': 'M', 'x': pts[0][0], 'y': pts[0][1]}]
    for i in range(len(pts) - 1):
        p0 = pts[i - 1] if i > 0 else pts[i]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[i + 2] if i + 2 < len(pts) else p2
        c1 = (p1[0] + (p2[0] - p0[0]) / 6.0, p1[1] + (p2[1] - p0[1]) / 6.0)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6.0, p2[1] - (p3[1] - p1[1]) / 6.0)
        commands.append({'cmd': 'C', 'x1': c1[0], 'y1': c1[1],
                         'x2': c2[0], 'y2': c2[1], 'x': p2[0], 'y': p2[1]})
    return commands


def arc_ring_path(cx: float, cy: float, rx: float, ry: float,
                  start_deg: float, sweep_deg: float, thickness: float) -> list[dict]:
    """An annular sector as one closed path."""
    sweep = max(-359.9, min(359.9, sweep_deg))
    irx = max(0.01, rx - thickness)
    iry = max(0.01, ry - thickness)
    steps = max(2, int(abs(sweep) / 4))
    outer = []
    inner = []
    for step in range(steps + 1):
        angle = math.radians(start_deg + sweep * step / steps)
        outer.append((cx + math.cos(angle) * rx, cy + math.sin(angle) * ry))
        inner.append((cx + math.cos(angle) * irx, cy + math.sin(angle) * iry))
    commands = [{'cmd': 'M', 'x': outer[0][0], 'y': outer[0][1]}]
    for point in outer[1:]:
        commands.append({'cmd': 'L', 'x': point[0], 'y': point[1]})
    for point in reversed(inner):
        commands.append({'cmd': 'L', 'x': point[0], 'y': point[1]})
    commands.append({'cmd': 'Z'})
    return commands


def pie_wedge_path(cx: float, cy: float, rx: float, ry: float,
                   start_deg: float, sweep_deg: float) -> list[dict]:
    sweep = max(-359.9, min(359.9, sweep_deg))
    steps = max(2, int(abs(sweep) / 4))
    commands = [{'cmd': 'M', 'x': cx, 'y': cy}]
    for step in range(steps + 1):
        angle = math.radians(start_deg + sweep * step / steps)
        commands.append({'cmd': 'L',
                         'x': cx + math.cos(angle) * rx,
                         'y': cy + math.sin(angle) * ry})
    commands.append({'cmd': 'Z'})
    return commands
