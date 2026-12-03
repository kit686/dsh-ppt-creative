"""Text layout: runs, paragraphs, vertical rhythm, and honest overflow flags.

The typography engine's job is to make text a *visual* element while keeping it
editable.  So every text node becomes one native text box: runs may differ in
family, weight, size, colour and tracking; paragraphs may differ in alignment,
leading and space-before; the box may rotate, run vertically, or shrink to fit.
Nothing is converted to outlines, so every glyph stays selectable in PowerPoint.

Overflow is measured before the file is written (see ``measure``) and, for
``autofit: shrink``, baked into ``<a:normAutofit>`` so PowerPoint applies the
same reduction the engine measured.
"""

from __future__ import annotations

import copy
import math
from copy import deepcopy

from lxml import etree
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

from .common import EMU_PER_PX, px, set_text_picture_fill, set_typeface, set_vertical_text
from .measure import auto_shrink, measure_block

ALIGN = {
    'left': PP_ALIGN.LEFT, 'center': PP_ALIGN.CENTER,
    'center ': PP_ALIGN.CENTER, 'centre': PP_ALIGN.CENTER,
    'right': PP_ALIGN.RIGHT, 'justify': PP_ALIGN.JUSTIFY,
    'distributed': PP_ALIGN.DISTRIBUTE, 'thai-distributed': PP_ALIGN.THAI_DISTRIBUTE,
}

ANCHOR = {
    'top': MSO_ANCHOR.TOP, 'middle': MSO_ANCHOR.MIDDLE, 'center': MSO_ANCHOR.MIDDLE,
    'centre': MSO_ANCHOR.MIDDLE, 'bottom': MSO_ANCHOR.BOTTOM,
}


def _norm_text(raw: dict, dna) -> tuple[list[dict], dict]:
    """Expand a text element into paragraph dicts and shared defaults."""
    family_role = str(raw.get('font') or 'body')
    family = dna.font(family_role) if family_role in dna.fonts else family_role
    size = float(raw.get('size') or 24)
    colour = raw.get('color') or dna.foreground
    weight = raw.get('weight') or ('bold' if raw.get('bold') else 'regular')
    tracking = float(raw.get('tracking') or raw.get('letterSpacing') or 0)
    line_height = raw.get('lineHeight') or raw.get('lineSpacing') or 1.0
    space_before = float(raw.get('spaceBefore') or 0)
    space_after = float(raw.get('spaceAfter') or 0)
    align = str(raw.get('align') or 'left')
    transform = str(raw.get('transform') or 'none')

    defaults = {
        'family': family, 'size': size, 'color': colour, 'weight': weight,
        'tracking': tracking, 'lineHeight': float(line_height),
        'spaceBefore': space_before, 'spaceAfter': space_after,
        'align': align, 'transform': transform,
        'fontLatin': raw.get('fontLatin') or '',
    }

    paragraphs: list[dict] = []
    if isinstance(raw.get('runs'), list) and raw.get('runs'):
        # explicit paragraphs: [[run, run], [run]]
        for entry in raw['runs']:
            if isinstance(entry, list):
                paragraphs.append({'runs': entry})
            elif isinstance(entry, dict):
                paragraphs.append({'runs': [entry]})
        if paragraphs and 'text' in raw:
            paragraphs[0]['runs'] = [{'text': str(raw.get('text'))}] + paragraphs[0]['runs']
    else:
        text = str(raw.get('text') or '')
        for line in text.split('\n'):
            paragraphs.append({'runs': [{'text': line}]})

    # Upper/lower case changes the *advance*, so it has to happen before anything is
    # measured. The loop below only transforms an explicitly declared run, which left
    # a block that says `transform: uppercase` on the element with its plain text in
    # `text` measuring `EVIDENCE · NOT · HYPE` as 186px while PowerPoint drew 268px:
    # capitals are wider in every face used here, and the element had 4.19pt of
    # tracking on top of the under-count.
    if transform in ('upper', 'uppercase', 'lower', 'lowercase'):
        for paragraph in paragraphs:
            for run in paragraph['runs']:
                if not isinstance(run, dict) or run.get('transform'):
                    continue
                body = str(run.get('text') or '')
                run['text'] = (body.upper() if transform in ('upper', 'uppercase')
                               else body.lower())

    for paragraph in paragraphs:
        for run in paragraph['runs']:
            if not isinstance(run, dict):
                continue
            if run.get('transform') or transform == 'uppercase':
                mode = run.get('transform') or transform
                if mode in ('upper', 'uppercase'):
                    run['text'] = str(run.get('text') or '').upper()
                elif mode in ('lower', 'lowercase'):
                    run['text'] = str(run.get('text') or '').lower()
        paragraph.setdefault('align', raw.get('align'))
    return paragraphs, defaults


def _run_family(run: dict, defaults: dict, dna) -> str:
    role = run.get('font') or defaults['family']
    return dna.font(role) if role in dna.fonts else role


def _run_size(run: dict, defaults: dict) -> float:
    return float(run.get('size') or defaults['size'])


def _run_text(paragraph: dict) -> str:
    return ''.join(str(run.get('text') or '') for run in paragraph['runs'] if isinstance(run, dict))


def measure_text(raw: dict, dna, box_w: float, box_h: float) -> dict:
    """Estimate the rendered block: lines, height, overflow, required size.

    For vertical text (``vertical: vert270`` and friends) PowerPoint lays glyphs
    along the box *height* and stacks columns across its width, so the two axes
    swap before measuring. Measuring a rotated column against its 34px width
    would report a 180px overflow on text that renders perfectly.
    """
    paragraphs, defaults = _norm_text(raw, dna)
    family = defaults['family']
    weight = str(defaults['weight']).lower() in ('bold', 'bolder', '700', '800', '900', 'semibold', 'heavy')
    size = defaults['size']
    tracking = defaults['tracking']
    spacing = defaults['lineHeight']
    space_after = defaults['spaceAfter']

    vertical = str(raw.get('vertical') or '')
    vertical = vertical in ('vert', 'vert270', 'eaVert', 'wordArtVert')
    if vertical:
        box_w, box_h = box_h, box_w

    insert = float(raw.get('inset') or 0)
    usable_w = max(8.0, box_w - insert * 2)
    usable_h = max(8.0, box_h - insert * 2)

    # **The line-length cap.** A prose band wider than forty characters at its own
    # size is not a paragraph, it is a line the eye has to track back from — the
    # Director's 0.2, and the reason `page-06`-style long strips read as a spec sheet.
    # Applied to the *measure*, never to the box: the box is the author's geometry and
    # the audit checks ink against it, so narrowing the box would move every element
    # the page placed relative to it. Narrowing the measure makes the paragraph wrap
    # earlier, inside the same box, which is exactly what more leading-margin does.
    #
    # Prose only. A caption is one line by design; capping it would wrap an axis label.
    #
    # **And only when the engine owns the break.** `write_text` emits hard `a:br`s for a
    # single-run paragraph (R11), which is the only case where a capped measure reaches
    # the file. For a multi-run paragraph PowerPoint keeps wrapping at the box — R11
    # deliberately leaves those alone — so capping the measurement would make the engine
    # describe a page it does not draw: `p14`'s caption row measured 4 lines and rendered
    # 3, which J1 reports as a line-count mismatch.
    from .voice import fit_width, register_of
    _probe_text = '\n'.join(_run_text(paragraph) for paragraph in paragraphs)
    _register = register_of(str(raw.get('name') or ''),
                            str(raw.get('kind') or 'text'),
                            float(raw.get('size') or size), _probe_text,
                            declared=str(raw.get('voiceRegister') or ''))
    _controllable = (all(len(paragraph['runs']) == 1 for paragraph in paragraphs)
                     and not vertical)
    usable_w = fit_width(usable_w, float(raw.get('size') or size), _register,
                         _probe_text, family, _controllable)

    # mixed sizes: measure each paragraph at its own size
    total = 0.0
    widest = 0.0
    lines: list[str] = []
    paragraph_lines: list[list[str]] = []
    overflow_w = False
    allow_wrap = raw.get('wrap') is not False
    space_before = float(raw.get('spaceBefore') or 0)
    # Tracking is declared in design px and written to the file as `a:spc` in points
    # (`_style_run` does `tracking * 0.75`), and 0.75 pt *is* 1 px on this canvas — the
    # page is 1280 px mapped to 960 pt. So the declared value is already the per-glyph
    # advance in design units and must be used as-is. Multiplying it by 0.75 here (a
    # change made and reverted in this round) shortens every tracked run by a quarter
    # of its letter-spacing, which is how p07's source line measured 568 px against
    # the 617 px box and still rendered two lines.
    for index, paragraph in enumerate(paragraphs):
        para_size = max((_run_size(run, defaults) for run in paragraph['runs']
                         if isinstance(run, dict)), default=size)
        para_bold = weight or any(str(run.get('weight', '')).lower() in ('bold', 'heavy')
                                  for run in paragraph['runs'] if isinstance(run, dict))
        shape = measure_block([_run_text(paragraph)], family, para_size, usable_w,
                              para_bold, tracking, allow_wrap=allow_wrap)
        # space-before is a gap *between* paragraphs, never above the first one
        total += shape.height * spacing + space_after
        if index > 0 and space_before:
            total += space_before
        widest = max(widest, shape.widest_line)
        lines.extend(shape.lines)
        paragraph_lines.append(list(shape.lines))
        overflow_w = overflow_w or shape.overflows_width

    size_used = max((_run_size(run, defaults) for paragraph in paragraphs
                     for run in paragraph['runs'] if isinstance(run, dict)), default=size)
    if raw.get('autofit') in ('shrink', 'shrinkText'):
        fitted = auto_shrink(
            [_run_text(p) for p in paragraphs], family, size, usable_w, usable_h,
            weight, tracking, spacing, space_after, allow_wrap,
        )
        scale = fitted / size if size else 1.0
        total *= scale
        widest *= scale
        overflow_w = False
        size_used *= scale

    return {
        'lines': lines,
        'paragraphLines': paragraph_lines,
        'lineCount': len(lines),
        'height': total,
        'widestLine': widest,
        'overflowX': overflow_w,
        'overflowY': total > usable_h + 1.0,
        'sizeUsed': size_used,
        'family': family,
        'text': '\n'.join(_run_text(p) for p in paragraphs),
        # `usable` is the *measure the type was wrapped at*, already narrowed by the line
        # cap and already net of the inset. `write_text` sets the frame's width from
        # `capacity` — the same number plus the inset back — so the frame and the line
        # set describe the same column. Keeping `usable` for the overflow tests and
        # publishing `capacity` for the geometry is what stops the two from drifting.
        'usable': (usable_w, usable_h),
        'capacity': usable_w + insert * 2,
    }


def snap_voice(raw: dict, dna) -> dict:
    """Pull a text element's sizes onto the deck's type scale, per *register*.

    The deck's `type_scale` is the type system; the pages kept inventing sizes beside
    it (9, 19, 20, 21, 22, 25, 26 — seven sizes used exactly once across seventeen
    pages), which is how a deck ends up with a consistent look and no ladder. The
    audit reports that as `type-scale-drift` at deck level, and fixing it page by page
    is how it comes back: the next page invents its own 23.

    **Registers, not one global ladder.** Snapping every size toward the same list
    would shrink a 96pt display numeral to the nearest step and enlarge a 9pt source
    line to the 11pt floor, and both changes are wrong for reasons that have nothing
    to do with tidiness:

    * a **display** size (≥ 54) is an object, not a text level: it is snapped only
      loosely, so 96 and 104 stay themselves instead of collapsing to one step;
    * a **furniture** size — a source line, a folio, an axis tick — likewise
      survives: 9, 9.5, 10, 10.5, 11 and 12 are all legitimate for it, and promoting
      a 9pt caption to 11 is louder, not more consistent;
    * everything in between is **prose** or **note**, and snaps normally — *after*
      the register's floor has had its say.

    **Round 12 split "micro" in two.** Until now one exemption covered everything
    ≤ 12.5px on the grounds that it must be furniture. It was not: prose paragraphs
    sat at 11–13px and inherited furniture's licence to be tiny, which is how 92.8%
    of the deck's characters ended up under 12 delivered points while no single rule
    was violated. Size cannot classify size — so the register is decided by role (see
    `voice.register_of`) and the floor is applied per register (`voice.settle_size`),
    before the ladder snap, so the two do not fight over the same element.

    A size that lands outside the tolerance of every step is left alone by
    `snap_size` (it refuses to invent a value), so a deliberate outlier still
    survives. That refusal is the difference between a type system and a straight
    jacket.
    """
    from .compose import snap_size
    from .voice import register_of, settle_size

    scale = sorted((float(value) for value in (dna.type_scale or [])), reverse=True)
    if not scale:
        return raw

    text = str(raw.get('text') or '')
    if not text and isinstance(raw.get('runs'), list):
        text = ''.join(
            str(run.get('text') or '')
            for group in raw['runs']
            for run in (group if isinstance(group, list) else [group])
            if isinstance(run, dict))
    size_probe = float(raw.get('size') or 0.0)
    # **A declared register outranks the name, here as everywhere else.**
    #
    # `settle_raw` (voice.py) already refuses to re-floor a layer that declares its
    # register, and for a stated reason: the emitter measured the box from that size, so
    # raising it afterwards keeps the old height and manufactures a `text-overflow-y`.
    # This function re-derived the register from the *name* instead, so a figure caption
    # emitted as `canopy-ridge-body-01` with `voiceRegister: note` was re-read as prose
    # (the name says `body`), floored to 16, and its 14pt line set was left inside a
    # 14pt-measured box — the transfer smoke deck reported it as `text-overflow-x`
    # 235px > 216px on three captions in one figure.
    #
    # Same rule, same reason: the emitter states the answer; a later pass that asks a
    # different question about the same element can only disagree with it.
    declared = str(raw.get('voiceRegister') or '').strip().lower()
    declared_voice = declared in ('display', 'prose', 'note', 'furniture')
    if declared_voice:
        register = declared
    else:
        register = register_of(str(raw.get('name') or ''), str(raw.get('kind') or 'text'),
                               size_probe, text, str(raw.get('role') or ''))

    def settle(size: float) -> float:
        if size <= 0:
            return size
        if size >= 54:
            # A display size is an object, not a text level. It is left exactly as the
            # page set it: 96 and 104 on p13 are a deliberate 8% difference between two
            # lines of one statement, and snapping both to the same step would erase
            # the only typographic decision on the page. The drift this function exists
            # to remove is in the *body* register, where a 19 and a 20 side by side are
            # an accident rather than a voice.
            return size
        # **A declared voice is not re-floored here either.** `settle_raw` already
        # returns a layer that declares its register untouched, and this pass used to
        # apply the floor anyway — the two halves of one rule disagreeing. The visible
        # result on a hand-authored deck: every 11px label the author measured a box
        # for became a 14px label inside an 11px box, wrapped onto two lines, and
        # pushed the second line through the block below it. `check` then reported
        # sixteen `text-collision` blockers on a page nobody had edited.
        #
        # The floor is a default for layers that did not say what voice they are in. A
        # layer that did say has already been measured at that size by whoever emitted
        # it, and re-sizing it afterwards can only invalidate their arithmetic.
        if declared_voice:
            return snap_size(size, dna) if register != 'furniture' else size
        # The floor comes first, and it is a *floor*, not a snap: a prose size raised
        # from 11 to 16 is then snapped to 16 (the ladder has a step there), while a
        # note raised from 9 to 14 lands on 14. Applying the ladder first would let it
        # pull 11 up to 13 and then hold it under the floor's 16, which is the same
        # bug as before with extra steps.
        floored = settle_size(size, register)
        if register == 'furniture':
            return floored
        return snap_size(floored, dna)

    out = dict(raw)
    if out.get('size') is not None:
        out['size'] = settle(float(out['size']))
    for key in ('captionSize', 'unitSize', 'markerSize', 'noteSize', 'itemSize'):
        if out.get(key) is not None:
            out[key] = settle(float(out[key]))
    runs = out.get('runs')
    if isinstance(runs, list):
        fixed = []
        for paragraph in runs:
            entries = paragraph if isinstance(paragraph, list) else [paragraph]
            kept = []
            for run in entries:
                if isinstance(run, dict) and run.get('size') is not None:
                    run = dict(run)
                    run['size'] = settle(float(run['size']))
                kept.append(run)
            fixed.append(kept if isinstance(paragraph, list) else kept[0])
        out['runs'] = fixed
    return out


def _emit_hard_breaks(paragraph, run, text: str, wanted: list[str]) -> bool:
    """Replace one run's text with the engine's own line set, hard-broken.

    **Why this exists.** Every other round measured the deck; PowerPoint still
    *drew* it, and it drew its own lines. The engine's wrap rules — 避头尾,
    bracket pairs as atoms, Latin words unbroken — only fed the audit, so the
    audit could bless a paragraph whose rendered second line began with `，`.
    Slide 6 and slides 11 proved it: one run, no ``a:br``, and PowerPoint broke
    after `…同向跳变` / `…坐标系里` and put `，` / `。` at the head of the next line.
    The `lang="en-US"/ea="zh-CN"` tags were already on those runs; the East Asian
    line-breaking rules PowerPoint applies depend on the East Asian *font* being
    the one that draws the punctuation, and a Latin run's full stop at a wrap
    point is a Latin character. Asking PowerPoint to apply kinsoku is asking it to
    disagree with the engine in a second place.

    So the engine's line set is written into the file. Once a paragraph contains
    ``a:br``, PowerPoint has no wrap decision left to make inside the spans
    between them, which is exactly the contract this round is after: *one*
    breaker, and it is the one that also produces the measurement.

    **When not to.** Only a paragraph made of a single run can be re-flowed this
    way: with two runs, the line boundary may fall inside a run, and splitting
    runs to match would rewrite the author's styling into the engine's line
    breaks. Those paragraphs keep PowerPoint's wrapping, and the self-check
    reports them rather than quietly blessing them. Likewise a `wrap: false`
    label is one line by contract and a vertical block lays glyphs along the
    other axis; neither is touched.

    Returns True when the text was replaced.
    """
    if len(wanted) <= 1:
        return False
    p = paragraph._p
    runs = list(p.findall(qn('a:r')))
    if len(runs) != 1:
        return False
    r = runs[0]
    rPr = r.find(qn('a:rPr'))
    # `a:br` is a **paragraph-level** element, a sibling of `a:r`, not a child of
    # it. Nesting a break inside a run produces a file PowerPoint refuses to open
    # ("PowerPoint could not open the file", with nothing else to go on), which is
    # how this was found; `validate_drawingml` passed it, because the tags are all
    # legal names in legal places as far as a name check can tell.
    #
    # So the single run is replaced by the alternating run / break sequence, each run
    # carrying a copy of the original's run properties so the author's styling
    # survives the split.
    #
    # **Every** measured line is followed by a break except the last: with wrapping
    # off, PowerPoint only breaks where an `a:br` tells it to, so a line set that is
    # short one break silently merges two lines into one — and a paragraph whose
    # remaining text has no break in front of it runs out of the box and is not drawn.
    # A *trailing* break would append an empty final line, so there are exactly
    # `len(wanted) - 1` of them.
    anchor = p.index(r)
    p.remove(r)
    for index, line in enumerate(wanted):
        node = etree.Element(qn('a:r'))
        if rPr is not None:
            node.append(deepcopy(rPr))
        text = etree.SubElement(node, qn('a:t'))
        text.text = line
        p.insert(anchor, node)
        anchor += 1
        if index < len(wanted) - 1:
            br = etree.Element(qn('a:br'))
            if rPr is not None:
                br.append(deepcopy(rPr))
            p.insert(anchor, br)
            anchor += 1
    return True


def write_text(shape, raw: dict, dna) -> dict:
    """Fill a text box from a spec element. Returns the measurement."""
    raw = snap_voice(raw, dna)
    frame = shape.text_frame
    paragraphs, defaults = _norm_text(raw, dna)
    inset = float(raw.get('inset') or 0)
    frame.margin_left = Emu(int(round(inset * EMU_PER_PX)))
    frame.margin_right = Emu(int(round(inset * EMU_PER_PX)))
    frame.margin_top = Emu(int(round(inset * EMU_PER_PX)))
    frame.margin_bottom = Emu(int(round(inset * EMU_PER_PX)))
    frame.word_wrap = raw.get('wrap') is not False
    frame.vertical_anchor = ANCHOR.get(str(raw.get('anchor') or 'top').lower(), MSO_ANCHOR.TOP)

    measurement = measure_text(raw, dna, px(shape.width), px(shape.height))

    autofit = raw.get('autofit')
    if autofit in ('shrink', 'shrinkText'):
        frame.auto_size = MSO_AUTO_SIZE.NONE
        _set_norm_autofit(frame, measurement, defaults['size'])
    else:
        frame.auto_size = MSO_AUTO_SIZE.NONE
        _clear_autofit(frame)

    vertical = raw.get('vertical')
    if vertical:
        set_vertical_text(frame, str(vertical))

    paragraph_lines = measurement.get('paragraphLines') or []
    hard_breaks = raw.get('hardBreaks') is not False
    emitted_breaks = False

    # **The box is narrowed to the measure the type was wrapped at.** `measure_text`
    # returns that measure as `usable[0]`: it is the caller's box narrowed by the line
    # cap. Writing the line set into a frame that kept the caller's full width would draw
    # the capped lines inside a wide box — the type correct, the shape not — and `p14`'s
    # caption row is the case that found this: 1120pt declared, 560 measured, and the
    # frame stayed at 1120 so its four measured lines rendered as three.
    #
    # The *audit* still measures against the declared box, which is the right contract:
    # the author said where the column is, and the engine is entitled to use less of it.
    _capacity = measurement.get('capacity')
    if _capacity and _capacity < px(shape.width) - 0.01:
        shape.width = Emu(int(round(_capacity * EMU_PER_PX)))

    # A picture-filled *run* needs a relationship id on the slide part, which only
    # the caller can create; it is passed in via ``_fillRid``.
    fill_rid = raw.get('_fillRid')
    fill_group = raw.get('fill') if isinstance(raw.get('fill'), dict) else {}
    fill_opacity = fill_group.get('opacity')
    fill_effect = fill_group.get('effect')

    for index, paragraph_spec in enumerate(paragraphs):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        align = paragraph_spec.get('align') or raw.get('align') or 'left'
        paragraph.alignment = ALIGN.get(str(align).lower(), PP_ALIGN.LEFT)
        spacing = paragraph_spec.get('lineHeight') or raw.get('lineHeight')
        if spacing:
            paragraph.line_spacing = float(spacing)
        before = paragraph_spec.get('spaceBefore', raw.get('spaceBefore'))
        after = paragraph_spec.get('spaceAfter', raw.get('spaceAfter'))
        # Space before belongs *between* paragraphs. Applying it to the first one
        # too would push the whole block down inside its box and make the measured
        # height disagree with the rendered one.
        if before and index > 0:
            paragraph.space_before = Pt(float(before) * 0.75)
        if after:
            paragraph.space_after = Pt(float(after) * 0.75)

        for run_spec in paragraph_spec['runs']:
            if not isinstance(run_spec, dict):
                run_spec = {'text': str(run_spec)}
            run = paragraph.add_run()
            run.text = str(run_spec.get('text') or '')
            _style_run(run, run_spec, defaults, dna)
            if fill_rid:
                set_text_picture_fill(run._r.get_or_add_rPr(), fill_rid, fill_opacity,
                                      fill_effect)

        # Hand the measured line set to the renderer, so the page PowerPoint draws
        # is the page this engine measured. See `_emit_hard_breaks`.
        if (hard_breaks and not vertical and len(paragraph_spec['runs']) == 1
                and raw.get('wrap') is not False and index < len(paragraph_lines)):
            if _emit_hard_breaks(paragraph, None, '', paragraph_lines[index]):
                emitted_breaks = True

    # Writing the breaks is not enough on its own: `word_wrap` stays on by default,
    # so PowerPoint re-breaks each engine line against the same box, and its own
    # rule for a line ending in `，` is to move that comma down alone — producing a
    # line that contains nothing but a comma. With the line set fixed, the box must
    # stop wrapping; otherwise the engine and PowerPoint are still both breaking,
    # which is the situation this round exists to end.
    #
    # Only when every paragraph got its breaks. A block with multi-run paragraphs
    # keeps PowerPoint's own wrapping, where it is the sole breaker and therefore
    # at least self-consistent.
    if emitted_breaks and all(
            len(spec_['runs']) == 1 for spec_ in paragraphs) and not vertical:
        frame.word_wrap = False

    if not paragraphs:
        frame.paragraphs[0].add_run().text = ''
    return measurement


def _style_run(run, spec: dict, defaults: dict, dna, ctx_shape=None) -> None:
    rPr = run._r.get_or_add_rPr()
    family = _run_family(spec, defaults, dna)
    latin = spec.get('fontLatin') or defaults.get('fontLatin')
    size = _run_size(spec, defaults)
    weight = str(spec.get('weight') or defaults['weight']).lower()
    bold = weight in ('bold', 'bolder', '700', '800', '900', 'semibold', 'heavy', 'black')
    italic = str(spec.get('style') or '').lower() in ('italic', 'oblique') or bool(spec.get('italic'))
    colour = spec.get('color') or defaults['color']
    tracking = float(spec.get('tracking', defaults['tracking']) or 0)
    set_typeface(
        rPr, family, size_pt=size * 0.75, bold=bold, italic=italic,
        color=dna.color(colour) if isinstance(colour, str) and not colour.startswith('#') else colour,
        opacity=spec.get('opacity'),
        tracking_pt=tracking * 0.75,
        latin_name=latin,
    )
    # PowerPoint needs the language tag to keep CJK line breaking consistent.
    for tag in ('a:lang',):
        for el in rPr.findall(qn(tag)):
            rPr.remove(el)
    lang = etree.SubElement(rPr, qn('a:lang'))
    lang.set('val', 'en-US')
    lang.set('ea', 'zh-CN')
    lang.set('cs', 'en-US')


def _set_norm_autofit(frame, measurement: dict, base_size: float) -> None:
    body = frame._txBody.find(qn('a:bodyPr'))
    for tag in ('a:noAutofit', 'a:spAutoFit', 'a:normAutofit'):
        for el in body.findall(qn(tag)):
            body.remove(el)
    scale = 1.0
    if measurement.get('sizeUsed') and base_size:
        scale = max(0.25, min(1.0, measurement['sizeUsed'] / base_size))
    el = etree.SubElement(body, qn('a:normAutofit'))
    el.set('fontScale', str(int(round(scale * 100000))))
    el.set('lnSpcReduction', '0')


def _clear_autofit(frame) -> None:
    body = frame._txBody.find(qn('a:bodyPr'))
    for tag in ('a:noAutofit', 'a:spAutoFit', 'a:normAutofit'):
        for el in body.findall(qn(tag)):
            body.remove(el)
    etree.SubElement(body, qn('a:noAutofit'))
