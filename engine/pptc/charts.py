"""Data visualisation: proportional geometry, not spreadsheet chart defaults.

Each variant is built from native shapes so it stays editable *and* can be
composed with typography and photography — a bar is a rectangle a designer can
drag, an arc is a shape with an adjustment handle, a timeline is a set of rules.
Every geometry is derived from the numbers with one shared scale function, so
proportionality is honest by construction.

``variant: 'native'`` is also available when a real PowerPoint chart object is
the right answer (its workbook is embedded and stays editable).
"""

from __future__ import annotations

import math

from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Emu, Pt

from .common import EMU_PER_PX, deg, emu, gradient_fill_el, replace_fill, solid_fill_el, srgb
from .primitives import (
    adjust, apply_fill, apply_stroke, arc_ring_path, custom_geometry, pie_wedge_path,
)
from .typography import ALIGN, ANCHOR, write_text



# ------------------------------------------------------------------ util ---

def _series(block: dict) -> list[dict]:
    series = block.get('series') or []
    out = []
    for item in series:
        if isinstance(item, dict):
            raw_value = item.get('value')
            numeric = None
            if isinstance(raw_value, (int, float)) and not isinstance(raw_value, bool):
                numeric = float(raw_value)
            elif isinstance(raw_value, str):
                try:
                    numeric = float(raw_value.strip())
                except ValueError:
                    numeric = None
            label = str(item.get('label') or item.get('name') or '')
            # a non-numeric "value" is a caption (timeline stages, phases), not a
            # magnitude: keep the text, treat the magnitude as absent
            caption = '' if numeric is not None else str(raw_value or '').strip()
            out.append({
                'label': label,
                'value': numeric if numeric is not None else 0.0,
                'hasValue': numeric is not None,
                'text': caption,
                'note': str(item.get('note') or caption or ''),
                'color': item.get('color'),
            })
        elif isinstance(item, (int, float)) and not isinstance(item, bool):
            out.append({'label': '', 'value': float(item), 'hasValue': True,
                        'text': '', 'note': '', 'color': None})
    return out


def _has_negative(values: list[float]) -> bool:
    return any(value < 0 for value in values)


def _span(values: list[float]) -> float:
    if not values:
        return 1.0
    top = max(values)
    low = min(values)
    return max(top - min(0.0, low), 1e-9) if _has_negative(values) else max(top, 1e-9)




def _textbox(ctx, x, y, w, h, text, *, size, colour, family=None, bold=False,
             align='left', anchor='top', tracking=0.0, opacity=None,
             line_height=None, italic=False, vertical=None, name=None):
    if not str(text or '').strip():
        return None
    body = ctx.slide.shapes.add_textbox(emu(x), emu(y), emu(max(w, 1)), emu(max(h, 1)))
    spec = {
        'text': str(text), 'size': size, 'color': colour,
        'font': family or ctx.dna.font('body'), 'weight': 'bold' if bold else 'regular',
        'align': align, 'anchor': anchor, 'tracking': tracking,
        'wrap': True,
    }
    if opacity is not None:
        spec['opacity'] = opacity
    if line_height:
        spec['lineHeight'] = line_height
    if italic:
        spec['style'] = 'italic'
    if vertical:
        spec['vertical'] = vertical
    if name:
        body.name = name
    write_text(body, spec, ctx.dna)
    return body


# ------------------------------------------------------------------ entry --

def draw_data(ctx, element) -> None:
    """Dispatch a ``data`` element to its variant renderer."""
    raw = element.raw
    variant = str(raw.get('variant') or 'bars').strip().lower()
    handler = _VARIANTS.get(variant)
    if handler is None:
        raise ValueError(f'unknown data variant "{variant}" '
                         f'(one of {sorted(_VARIANTS)})')
    handler(ctx, element)


# ------------------------------------------------------------------ bars ---

def _bars(ctx, element) -> None:
    raw = element.raw
    block = raw.get('data') or {}
    series = _series(block)
    if not series:
        return
    values = [item['value'] for item in series]
    span = _span(values)
    direction = str(raw.get('direction') or block.get('direction') or 'horizontal').lower()
    palette = raw.get('colors') or block.get('colors') or []
    base_colour = ctx.dna.color(raw.get('color') or 'accent')
    track = raw.get('trackColor')
    gap_ratio = float(raw.get('gap') if raw.get('gap') is not None else 0.42)
    label_size = float(raw.get('labelSize') or 16)
    value_size = float(raw.get('valueSize') or 28)
    show_values = raw.get('showValues') is not False
    label_colour = ctx.dna.color(raw.get('labelColor') or 'foreground')
    value_colour = ctx.dna.color(raw.get('valueColor') or 'foreground')

    x, y, w, h = element.x, element.y, element.w, element.h
    count = len(series)

    if direction.startswith('v'):
        slot = w / count
        bar_w = slot * (1.0 - gap_ratio)
        label_h = label_size * 1.6 if block.get('labels') is not False else 0
        plot_h = h - label_h - (value_size * 1.4 if show_values else 0)
        zero_y = y + plot_h
        for index, item in enumerate(series):
            colour = ctx.dna.color(palette[index]) if index < len(palette) else base_colour
            if item['color']:
                colour = ctx.dna.color(item['color'])
            ratio = abs(item['value']) / span
            bar_h = max(2.0, plot_h * ratio)
            bx = x + slot * index + (slot - bar_w) / 2.0
            by = zero_y - bar_h if item['value'] >= 0 else zero_y
            shape = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(bx), emu(by),
                                               emu(bar_w), emu(bar_h))
            apply_fill(shape, {'color': colour}, element.opacity)
            apply_stroke(shape, None)
            shape.name = f'bar:{item["label"]}'
            ctx.register(shape, 'data', element)
            if show_values:
                _textbox(ctx, bx - slot * 0.1, by - value_size * 1.35, bar_w + slot * 0.2,
                         value_size * 1.2, _fmt(item['value']), size=value_size,
                         colour=value_colour, bold=True, align='center',
                         family=ctx.dna.font('display'))
            if label_h:
                _textbox(ctx, x + slot * index, y + h - label_h, slot, label_h,
                         item['label'], size=label_size, colour=label_colour,
                         align='center', anchor='middle')
    else:
        slot = h / count
        bar_h = slot * (1.0 - gap_ratio)
        label_w = float(raw.get('labelWidth') or max(90.0, w * 0.18))
        value_w = float(raw.get('valueWidth') or value_size * 3.2)
        plot_w = w - label_w - (value_w if show_values else 0)
        for index, item in enumerate(series):
            colour = ctx.dna.color(palette[index]) if index < len(palette) else base_colour
            if item['color']:
                colour = ctx.dna.color(item['color'])
            ratio = abs(item['value']) / span
            bar_w = max(2.0, plot_w * ratio)
            by = y + slot * index + (slot - bar_h) / 2.0
            if track:
                ghost = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(x + label_w),
                                                   emu(by), emu(plot_w), emu(bar_h))
                apply_fill(ghost, {'color': ctx.dna.color(track)}, element.opacity * 0.5)
                apply_stroke(ghost, None)
                ghost.name = f'bar-track:{item["label"]}'
                ctx.register(ghost, 'data', element)
            shape = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(x + label_w),
                                               emu(by), emu(bar_w), emu(bar_h))
            apply_fill(shape, {'color': colour}, element.opacity)
            apply_stroke(shape, None)
            shape.name = f'bar:{item["label"]}'
            ctx.register(shape, 'data', element)
            if label_w:
                _textbox(ctx, x, by, label_w - 12, bar_h, item['label'],
                         size=label_size, colour=label_colour, anchor='middle')
            if show_values:
                _textbox(ctx, x + label_w + bar_w + 8, by, value_w, bar_h,
                         _fmt(item['value']), size=value_size, colour=value_colour,
                         bold=True, anchor='middle', family=ctx.dna.font('display'))


def _fmt(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return f'{value:g}'


# --------------------------------------------------------------- donut -----

def _donut(ctx, element) -> None:
    raw = element.raw
    block = raw.get('data') or {}
    series = _series(block)
    if not series:
        return
    palette = raw.get('colors') or block.get('colors') or []
    base = ctx.dna.color(raw.get('color') or 'accent')
    total = sum(max(0.0, item['value']) for item in series) or 1.0
    thickness = float(raw.get('thickness') or 0.16)
    gap = float(raw.get('gapDeg') or 1.5)
    start = float(raw.get('startDeg') or -90)

    size = min(element.w, element.h)
    cx = element.cx
    cy = element.cy
    rx = size / 2.0
    ry = size / 2.0
    inner = rx * (1.0 - thickness)

    angle = start
    for index, item in enumerate(series):
        sweep = 360.0 * max(0.0, item['value']) / total
        if sweep <= 0:
            continue
        colour = ctx.dna.color(palette[index]) if index < len(palette) else base
        if item['color']:
            colour = ctx.dna.color(item['color'])
        commands = arc_ring_path(cx, cy, rx, ry, angle + gap / 2, max(0.4, sweep - gap),
                                 rx - inner)
        shape = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(cx - rx), emu(cy - ry),
                                           emu(rx * 2), emu(ry * 2))
        custom_geometry(shape, commands, (cx - rx, cy - ry, rx * 2, ry * 2))
        apply_fill(shape, {'color': colour}, element.opacity)
        apply_stroke(shape, None)
        shape.name = f'arc:{item["label"]}'
        ctx.register(shape, 'data', element)
        angle += sweep

    centre = raw.get('center') or block.get('center')
    if centre:
        _textbox(ctx, cx - inner * 0.92, cy - inner * 0.62, inner * 1.84, inner * 0.9,
                 str(centre), size=float(raw.get('centerSize') or inner * 0.42),
                 colour=ctx.dna.color(raw.get('centerColor') or 'foreground'),
                 bold=True, align='center', anchor='middle',
                 family=ctx.dna.font('display'))
        caption = raw.get('caption') or block.get('caption')
        if caption:
            _textbox(ctx, cx - inner * 0.92, cy + inner * 0.28, inner * 1.84, inner * 0.5,
                     str(caption), size=float(raw.get('captionSize') or 14),
                     colour=ctx.dna.color(raw.get('captionColor') or 'muted'),
                     align='center', anchor='top')


# ---------------------------------------------------------------- gauge ---

def _gauge(ctx, element) -> None:
    raw = element.raw
    block = raw.get('data') or {}
    value = float(block.get('value') or 0)
    maximum = float(block.get('max') or 100)
    ratio = max(0.0, min(1.0, value / maximum if maximum else 0))
    start = float(raw.get('startDeg') or 180)
    sweep_total = float(raw.get('sweepDeg') or 180)
    thickness = float(raw.get('thickness') or 0.14)
    cx, cy = element.cx, element.cy
    rx = element.w / 2.0
    ry = element.h / 2.0 if raw.get('squash') else rx
    track_colour = ctx.dna.color(raw.get('trackColor') or 'muted')
    fill_colour = ctx.dna.color(raw.get('color') or 'accent')

    track = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(cx - rx), emu(cy - ry),
                                       emu(rx * 2), emu(ry * 2))
    custom_geometry(track, arc_ring_path(cx, cy, rx, ry, start, sweep_total, rx * thickness),
                    (cx - rx, cy - ry, rx * 2, ry * 2))
    apply_fill(track, {'color': track_colour}, element.opacity * 0.35)
    apply_stroke(track, None)
    ctx.register(track, 'data', element)

    if ratio > 0:
        arc = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(cx - rx), emu(cy - ry),
                                         emu(rx * 2), emu(ry * 2))
        custom_geometry(arc, arc_ring_path(cx, cy, rx, ry, start, sweep_total * ratio,
                                           rx * thickness),
                        (cx - rx, cy - ry, rx * 2, ry * 2))
        apply_fill(arc, {'color': fill_colour}, element.opacity)
        apply_stroke(arc, None)
        ctx.register(arc, 'data', element)

    label = raw.get('label') or block.get('label')
    if label:
        _textbox(ctx, element.x, cy - element.h * 0.18, element.w, element.h * 0.44,
                 str(label), size=float(raw.get('valueSize') or element.h * 0.34),
                 colour=ctx.dna.color(raw.get('valueColor') or 'foreground'),
                 bold=True, align='center', anchor='bottom',
                 family=ctx.dna.font('display'))


# ------------------------------------------------------------- timeline ---

def _timeline(ctx, element) -> None:
    raw = element.raw
    block = raw.get('data') or {}
    series = _series(block)
    if not series:
        return
    horizontal = str(raw.get('direction') or 'horizontal').lower().startswith('h')
    line_colour = ctx.dna.color(raw.get('lineColor') or 'muted')
    base = ctx.dna.color(raw.get('color') or 'accent')
    dot = float(raw.get('dot') or 12)
    x, y, w, h = element.x, element.y, element.w, element.h

    if horizontal:
        # A rising axis: the slope carries "acceleration" before any label does.
        slope = float(raw.get('slope') or 0.0)
        top_y = y + float(raw.get('axisOffset') or h * 0.5)
        bottom_y = top_y + slope
        axis_y0, axis_y1 = (bottom_y, top_y) if slope else (top_y, top_y)
        steps = max(1, len(series) - 1)
        step = w / steps if steps else w

        def axis_at(index: int) -> float:
            if not slope:
                return top_y
            return axis_y0 + (axis_y1 - axis_y0) * (index / steps)

        axis = ctx.slide.shapes.add_connector(
            1, emu(x), emu(axis_y0), emu(x + step * steps), emu(axis_y1))
        apply_stroke(axis, {'color': line_colour,
                            'width': float(raw.get('lineWidth') or 1.0),
                            'opacity': 80})
        ctx.register(axis, 'data', element)

        for index, item in enumerate(series):
            px_ = x + step * index
            ay = axis_at(index)
            colour = ctx.dna.color(item['color']) if item['color'] else base
            last = index == len(series) - 1
            circle = ctx.slide.shapes.add_shape(
                MSO_SHAPE.OVAL, emu(px_ - dot / 2), emu(ay - dot / 2), emu(dot), emu(dot))
            apply_fill(circle, {'color': colour}, element.opacity)
            apply_stroke(circle, {'color': ctx.dna.background,
                                  'width': 3 if last else 2})
            circle.name = f'timeline-dot:{item["label"]}'
            ctx.register(circle, 'data', element)

            label_w = min(step * 0.94, 240)
            grow = float(raw.get('grow') or 0.0)
            size = float(raw.get('labelSize') or 22)
            if grow:
                size = size * (1.0 + grow * (index / max(1, steps)))
            # year above the axis; stage + note below it, always the same side
            _textbox(ctx, px_ - label_w / 2, ay - size * 1.62, label_w, size * 1.5,
                     item['label'], size=size,
                     colour=ctx.dna.color(raw.get('labelColor') or 'foreground'),
                     bold=True, align='center', anchor='bottom',
                     family=ctx.dna.font('display'))
            stage = item.get('text') or ''
            if stage:
                _textbox(ctx, px_ - label_w / 2, ay + 18, label_w, 26, stage,
                         size=float(raw.get('stageSize') or 15),
                         colour=colour, bold=True, align='center', anchor='top',
                         family=ctx.dna.font('display'))
            if item['note'] and item['note'] != stage:
                _textbox(ctx, px_ - label_w / 2, ay + 48, label_w, 40, item['note'],
                         size=float(raw.get('noteSize') or 13),
                         colour=ctx.dna.color(raw.get('noteColor') or 'muted'),
                         align='center', anchor='top')
    else:
        axis_x = x + float(raw.get('axisOffset') or w * 0.3)
        rule = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(axis_x - 0.6), emu(y),
                                          emu(1.2), emu(h))
        apply_fill(rule, {'color': line_colour}, element.opacity * 70)
        apply_stroke(rule, None)
        ctx.register(rule, 'data', element)
        step = h / max(1, len(series) - 1) if len(series) > 1 else h
        for index, item in enumerate(series):
            py_ = y + step * index if len(series) > 1 else y + h / 2
            circle = ctx.slide.shapes.add_shape(MSO_SHAPE.OVAL, emu(axis_x - dot / 2),
                                                emu(py_ - dot / 2), emu(dot), emu(dot))
            apply_fill(circle, {'color': item.get('color') and ctx.dna.color(item['color']) or base},
                       element.opacity)
            apply_stroke(circle, {'color': ctx.dna.background, 'width': 3})
            ctx.register(circle, 'data', element)
            _textbox(ctx, axis_x + 26, py_ - 16, w - (axis_x - x) - 26, 32, item['label'],
                     size=float(raw.get('labelSize') or 20),
                     colour=ctx.dna.color(raw.get('labelColor') or 'foreground'),
                     bold=True, anchor='middle', family=ctx.dna.font('display'))
            if item.get('text'):
                _textbox(ctx, axis_x + 26, py_ + 18, w - (axis_x - x) - 26, 24,
                         item['text'], size=float(raw.get('stageSize') or 14),
                         colour=base, anchor='top')


# ----------------------------------------------------------------- flow ---

def _flow(ctx, element) -> None:
    raw = element.raw
    block = raw.get('data') or {}
    series = _series(block)
    if not series:
        return
    horizontal = str(raw.get('direction') or 'horizontal').lower().startswith('h')
    base = ctx.dna.color(raw.get('color') or 'accent')
    line_colour = ctx.dna.color(raw.get('lineColor') or 'muted')
    x, y, w, h = element.x, element.y, element.w, element.h
    count = len(series)
    step = (w / count) if horizontal else (h / count)

    for index, item in enumerate(series):
        colour = ctx.dna.color(item['color']) if item['color'] else base
        if horizontal:
            node_x = x + step * index
            node_y = y
            node_w = step * float(raw.get('nodeWidth') or 0.62)
            node_h = h
        else:
            node_x = x
            node_y = y + step * index
            node_w = w
            node_h = step * float(raw.get('nodeWidth') or 0.62)
        node = ctx.slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE if raw.get('rounded') else MSO_SHAPE.RECTANGLE,
            emu(node_x), emu(node_y), emu(node_w), emu(node_h))
        if raw.get('rounded'):
            adjust(node, 'adj', float(raw.get('radius') or 0.06))
        apply_fill(node, {'color': colour}, element.opacity * (0.16 if raw.get('ghost') else 1.0))
        apply_stroke(node, {'color': colour, 'width': float(raw.get('lineWidth') or 1.4)})
        node.name = f'flow-node:{item["label"]}'
        ctx.register(node, 'data', element)
        inset = node_w * 0.07
        _textbox(ctx, node_x + inset, node_y + node_h * 0.16, node_w - inset * 2, node_h * 0.34,
                 item['label'], size=float(raw.get('labelSize') or min(22, node_h * 0.24)),
                 colour=ctx.dna.color(raw.get('labelColor') or 'foreground'), bold=True,
                 family=ctx.dna.font('display'))
        if item['note']:
            _textbox(ctx, node_x + inset, node_y + node_h * 0.52, node_w - inset * 2,
                     node_h * 0.34, item['note'],
                     size=float(raw.get('noteSize') or 13),
                     colour=ctx.dna.color(raw.get('noteColor') or 'muted'))
        if index < count - 1 and raw.get('connectors') is not False:
            if horizontal:
                ax0 = node_x + node_w
                ax1 = x + step * (index + 1)
                ay = node_y + node_h / 2
                arrow = ctx.slide.shapes.add_connector(1, emu(ax0 + 4), emu(ay), emu(ax1 - 4), emu(ay))
            else:
                ax = node_x + node_w / 2
                arrow = ctx.slide.shapes.add_connector(1, emu(ax), emu(node_y + node_h + 4),
                                                       emu(ax), emu(y + step * (index + 1) - 4))
            apply_stroke(arrow, {'color': line_colour, 'width': float(raw.get('connectorWidth') or 1.2),
                                 'dash': 'sysDash', 'arrows': 'end'})
            ctx.register(arrow, 'data', element)


# ------------------------------------------------------------ hierarchy ---

def _hierarchy(ctx, element) -> None:
    raw = element.raw
    block = raw.get('data') or {}
    series = _series(block)
    if not series:
        return
    base = ctx.dna.color(raw.get('color') or 'accent')
    depth_colours = raw.get('colors') or block.get('colors') or []
    x, y, w, h = element.x, element.y, element.w, element.h
    top_h = h * float(raw.get('rootHeight') or 0.26)
    root = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(x), emu(y), emu(w * 0.42), emu(top_h))
    apply_fill(root, {'color': base}, element.opacity)
    apply_stroke(root, None)
    ctx.register(root, 'data', element)
    _textbox(ctx, x + 18, y + top_h * 0.2, w * 0.42 - 36, top_h * 0.6, series[0]['label'],
             size=float(raw.get('rootSize') or min(26, top_h * 0.42)),
             colour=ctx.dna.color(raw.get('rootColor') or 'background'), bold=True,
             anchor='middle', family=ctx.dna.font('display'))
    trunk_x = x + 18
    trunk = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(trunk_x - 0.6), emu(y + top_h),
                                       emu(1.2), emu(h - top_h))
    apply_fill(trunk, {'color': ctx.dna.color('muted')}, element.opacity * 0.5)
    apply_stroke(trunk, None)
    ctx.register(trunk, 'data', element)

    rows = series[1:]
    row_h = (h - top_h) / max(1, len(rows))
    for index, item in enumerate(rows):
        colour = ctx.dna.color(depth_colours[index % len(depth_colours)]) if depth_colours else \
            ctx.dna.color('foreground')
        row_y = y + top_h + row_h * index + row_h * 0.16
        bar = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(trunk_x + 22), emu(row_y),
                                         emu(w - (trunk_x - x) - 22), emu(row_h * 0.66))
        apply_fill(bar, {'color': colour}, element.opacity * (0.1 + 0.12 * index))
        apply_stroke(bar, {'color': colour, 'width': 1.0})
        ctx.register(bar, 'data', element)
        _textbox(ctx, trunk_x + 42, row_y, w * 0.5, row_h * 0.66, item['label'],
                 size=float(raw.get('labelSize') or min(20, row_h * 0.34)),
                 colour=ctx.dna.color(raw.get('labelColor') or 'foreground'), anchor='middle')
        if item['value']:
            _textbox(ctx, x + w - 120, row_y, 100, row_h * 0.66, _fmt(item['value']),
                     size=float(raw.get('valueSize') or 15), colour=colour, bold=True,
                     align='right', anchor='middle', family=ctx.dna.font('mono'))


# ------------------------------------------------------------------ area ---

def _area(ctx, element) -> None:
    raw = element.raw
    block = raw.get('data') or {}
    series = _series(block)
    if len(series) < 2:
        return
    values = [item['value'] for item in series]
    low = min(0.0, min(values))
    top = max(values)
    span = max(top - low, 1e-9)
    x, y, w, h = element.x, element.y, element.w, element.h
    base = ctx.dna.color(raw.get('color') or 'accent')

    points = []
    for index, item in enumerate(series):
        px_ = x + w * (index / (len(series) - 1))
        py_ = y + h - h * ((item['value'] - low) / span)
        points.append({'x': px_, 'y': py_})

    area_pts = [{'x': points[0]['x'], 'y': y + h}] + points + [{'x': points[-1]['x'], 'y': y + h}]
    from .primitives import smooth_path
    commands = smooth_path(area_pts)
    shape = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(x), emu(y), emu(w), emu(h))
    custom_geometry(shape, commands, (x, y, w, h))
    fill = {
        'gradient': [
            {'pos': 0, 'color': base, 'opacity': 62},
            {'pos': 100, 'color': base, 'opacity': 0},
        ],
        'angle': 90,
    }
    apply_fill(shape, fill, element.opacity)
    apply_stroke(shape, None)
    ctx.register(shape, 'data', element)

    line = ctx.slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, emu(x), emu(y), emu(w), emu(h))
    custom_geometry(line, smooth_path(points), (x, y, w, h))
    apply_fill(line, {'none': True})
    apply_stroke(line, {'color': base, 'width': float(raw.get('lineWidth') or 2.4),
                        'join': 'round'})
    ctx.register(line, 'data', element)

    if raw.get('dots'):
        for index, point in enumerate(points):
            dot = float(raw.get('dot') or 8)
            circle = ctx.slide.shapes.add_shape(MSO_SHAPE.OVAL, emu(point['x'] - dot / 2),
                                               emu(point['y'] - dot / 2), emu(dot), emu(dot))
            apply_fill(circle, {'color': base}, element.opacity)
            apply_stroke(circle, {'color': ctx.dna.background, 'width': 2})
            ctx.register(circle, 'data', element)
            if series[index]['label']:
                _textbox(ctx, point['x'] - 50, point['y'] + dot * 0.9, 100, 24,
                         series[index]['label'], size=float(raw.get('labelSize') or 13),
                         colour=ctx.dna.color(raw.get('labelColor') or 'muted'),
                         align='center')


# ----------------------------------------------------------------- slope ---

def _slope(ctx, element) -> None:
    raw = element.raw
    block = raw.get('data') or {}
    series = _series(block)
    if len(series) < 2:
        return
    values = [item['value'] for item in series]
    top = max(values) or 1.0
    low = min(values)
    span = max(top - low, 1e-9)
    x, y, w, h = element.x, element.y, element.w, element.h
    base = ctx.dna.color(raw.get('color') or 'accent')
    x0 = x + w * 0.1
    x1 = x + w * 0.78
    ys = [y + h - h * ((value - low) / span) for value in values]
    connector = ctx.slide.shapes.add_connector(1, emu(x0), emu(ys[0]), emu(x1), emu(ys[1]))
    apply_stroke(connector, {'color': base, 'width': float(raw.get('lineWidth') or 3)})
    ctx.register(connector, 'data', element)
    for index, (value, ypos) in enumerate(zip(values, ys)):
        dot = float(raw.get('dot') or 13)
        cx = x0 if index == 0 else x1
        circle = ctx.slide.shapes.add_shape(MSO_SHAPE.OVAL, emu(cx - dot / 2), emu(ypos - dot / 2),
                                           emu(dot), emu(dot))
        apply_fill(circle, {'color': base if index else ctx.dna.foreground}, element.opacity)
        apply_stroke(circle, None)
        ctx.register(circle, 'data', element)
        label_x = x if index == 0 else x + w * 0.82
        _textbox(ctx, label_x, ypos - 34, w * 0.18, 30, _fmt(value),
                 size=float(raw.get('valueSize') or 26), colour=base if not index else
                 ctx.dna.color('foreground'), bold=True,
                 align='right' if index == 0 else 'left',
                 family=ctx.dna.font('display'))
        _textbox(ctx, label_x, ypos + 4, w * 0.18, 24, series[index]['label'],
                 size=float(raw.get('labelSize') or 12),
                 colour=ctx.dna.color('muted'),
                 align='right' if index == 0 else 'left')


# ---------------------------------------------------------------- waffle ---

def _waffle(ctx, element) -> None:
    raw = element.raw
    block = raw.get('data') or {}
    ratio = float(block.get('ratio') or block.get('value') or 0) / (float(block.get('max') or 100))
    ratio = max(0.0, min(1.0, ratio))
    cols = int(raw.get('columns') or 10)
    rows = int(raw.get('rows') or 10)
    gap = float(raw.get('gap') or 4)
    cell_w = (element.w - gap * (cols - 1)) / cols
    cell_h = (element.h - gap * (rows - 1)) / rows
    total = cols * rows
    lit = int(round(total * ratio))
    on = ctx.dna.color(raw.get('color') or 'accent')
    off = ctx.dna.color(raw.get('trackColor') or 'muted')
    for index in range(total):
        col = index % cols
        row = index // cols
        cx = element.x + col * (cell_w + gap)
        cy = element.y + row * (cell_h + gap)
        colour = on if index < lit else off
        opacity = element.opacity * (1.0 if index < lit else 0.22)
        cell = ctx.slide.shapes.add_shape(MSO_SHAPE.OVAL if raw.get('dots') else MSO_SHAPE.RECTANGLE,
                                          emu(cx), emu(cy), emu(cell_w), emu(cell_h))
        apply_fill(cell, {'color': colour}, opacity)
        apply_stroke(cell, None)
        ctx.register(cell, 'data', element)


# ---------------------------------------------------------------- native ---

def _native(ctx, element) -> None:
    raw = element.raw
    block = raw.get('data') or {}
    series = _series(block)
    if not series:
        return
    data = CategoryChartData()
    data.categories = [item['label'] or f'#{index + 1}' for index, item in enumerate(series)]
    data.add_series(str(block.get('name') or 'series'), [item['value'] for item in series])
    kind = str(raw.get('chart') or 'bar').lower()
    mapping = {
        'bar': XL_CHART_TYPE.BAR_CLUSTERED, 'column': XL_CHART_TYPE.COLUMN_CLUSTERED,
        'line': XL_CHART_TYPE.LINE_MARKERS, 'area': XL_CHART_TYPE.AREA,
        'pie': XL_CHART_TYPE.PIE, 'doughnut': XL_CHART_TYPE.DOUGHNUT,
        'scatter': XL_CHART_TYPE.XY_SCATTER,
    }
    chart_shape = ctx.slide.shapes.add_chart(
        mapping.get(kind, XL_CHART_TYPE.COLUMN_CLUSTERED),
        emu(element.x), emu(element.y), emu(element.w), emu(element.h), data)
    chart = chart_shape.chart
    chart.has_legend = bool(raw.get('legend'))
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
    chart.font.size = Pt(float(raw.get('fontSize') or 11))
    ctx.register(chart_shape, 'data', element)


_VARIANTS = {
    'bars': _bars, 'bar': _bars, 'columns': _bars,
    'donut': _donut, 'ring': _donut, 'arc': _donut,
    'gauge': _gauge,
    'timeline': _timeline,
    'flow': _flow, 'process': _flow,
    'hierarchy': _hierarchy, 'tree': _hierarchy,
    'area': _area, 'sparkline': _area,
    'slope': _slope, 'comparison': _slope,
    'waffle': _waffle, 'dotmatrix': _waffle,
    'native': _native,
}
