"""The visual audit: measurable design criticism, page by page and deck-wide.

Two evidence sources, used for what each is good at.

*Spec geometry* answers questions about intent — what overflows, what collides,
what sits off the safe area, how big the type is relative to the canvas, whether
two pages are built from the same shapes.

*Rendered pixels* answer questions about appearance — the real contrast between
glyphs and what sits behind them, whether a picture crop cut the subject, whether
a page actually came out blank.  A pixel check is only run when a render exists;
otherwise the finding is reported as "not measured" rather than assumed fine.

Findings carry a severity, a page, a machine-readable code, a human sentence, and
a concrete fix.  ``regenerate`` lists the pages worth rebuilding.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from dataclasses import asdict, dataclass, field

from PIL import Image

from .common import CANVAS_H, CANVAS_W, contrast_ratio, parse_color

# The raster width the deck is delivered at, and therefore the width at which an
# image's *effective* resolution is judged. It is a publishing decision, not an
# engine constant — 1600 is what `render()` is called with and what the deck's own
# page PNGs are — so it is named here rather than inlined, and a deck delivered at a
# different width can pass its own value to `_check_images`.
RENDER_WIDTH = 1600.0
from .layout import (Composition, OPTICAL_INDENTS, MISALIGNMENT_WINDOW, analyse,
                     focal_ratio, resolve_page)
from .measure import line_height, text_width
from .scene import Element, Page, Spec
from .structure import data_figures, glyph_width, has_scale

SEVERITY_ORDER = {'blocker': 0, 'major': 1, 'minor': 2, 'info': 3}

# thresholds a human designer would also call failures
MIN_CONTRAST_LARGE = 3.0
MIN_CONTRAST_BODY = 4.5
MIN_COVERAGE = 0.045

# **The floor below which contrast stops being a judgement and becomes a fact.**
#
# Until this existed, `low-contrast` had two tiers and both were advisory: body text at
# 3.0:1 was a `major`, and body text at 1.2:1 was *also* a `major`. Those are not the same
# event. 3.0:1 is "this wants improving"; 1.2:1 is two greys of nearly equal value, and on
# a projector it is not dim, it is absent. Calling both `major` meant the report could not
# distinguish them, and once `regenerate` stopped carrying majors (see the note at the
# verdict block) a page printed at 1.2:1 would have had nobody watching it at all.
#
# **2.0 is my number, not a standard's.** WCAG's lowest tier is 3.0 and it is for *large*
# text; reusing it here would turn an existing advisory into a veto and start charging the
# audit for taste. 2.0 sits under every defensible intent: below it there is no palette
# choice, no atmospheric photograph and no brand colour that survives a beamer. Arguing the
# number is legitimate; leaving it at `major` is not, because `major` no longer drives
# anything.
MIN_CONTRAST_FLOOR = 2.0

# **一块字的底有多不均匀，才算"照片/渐变"，而不是"实心色块"。**
#
# 相对亮度跨度为 0 是纯色块；实测两个极端：
#   * 《台账》p08 一块 15px 正文压在纸的照片上：跨度 **0.912**（黑缝 0.001 → 纸面 0.913）
#   * 封面压在纯色 rect 上的标签：跨度 **0.00**
# 中间那一大段（0.02–0.20）是渐变的正常范围：可见的过渡，但一个字只压在其中一小段。
#
# **0.20 是估的，估法写在这里**：它要能把"整块字跨过了照片的高光和阴影"与
# "整块字坐在一条平缓渐变上"分开，而 0.20 在 8 位 RGB 上大约是 68 级的亮度落差——
# 一块字内部差 68 级，读者已经在不同的底色上读同一段话了。
#
# 超过它，中位数就不再代表"这块字有多好读"，判据换成"最差的那一格有多差"。
_UNEVEN_GROUND_LUMA = 0.20

# **哪些像素算"笔画"，不算"底"。**
#
# `_worst_window_contrast` 要回答"这块字的底有多暗"，而文字盒里的像素有两个来源：
# 底，和字自己的笔画。笔画当然和墨色接近——把它们算进底里，算出来永远是"黑压黑 1:1"。
#
# 实测：第一版没排除笔画，**13 个纯色页全部被报成 blocker**，其中包括一个 21px 标题
# 量出「中位 15.6:1 / 最差 2.0:1」——那 2.0 就是字自己。
#
# 60 是欧氏距离，在 0–441 的尺度上取得很松：**宁可多排掉一些（把稍暗的底也当成笔画），
# 也不要少排**。少排的代价是假阳性把整本册子判死；多排的代价只是漏掉一点最暗的底，
# 而那种底在均匀页面上根本不存在（那些页面走的是另一条分支）。
_GLYPH_TOLERANCE = 60.0

# **`timid-page` 的两个阈值，来源写在这里（总监 R23 §4 要求交代）。**
#
# 两个都不是量出来的，是**估的**，且估法写在下面：
#
# 1. `TIMID_TYPE_SHARE = 0.10` 是**总监 R21/R23 逐字给的数**（「最大字号 ≥ 画布高
#    10%」），不是本项目测的。它的来源是排版惯例：一页上"主张"级字号的常见下限在
#    版心高度的 1/10 上下。
# 2. `TIMID_SHAPE_SHARE = 0.18` 同样是总监给的数（「或单个图元 ≥ 画布 18%」）。
#
# **这两个数为什么可以在 R24 用而不算"新造常数"（规矩第 3 条）。**规矩原文是
# 「能从版式已声明的数里读到的，不要新造」。这两个数不是从某页读出来的，所以它们是新造的
# ——报告里就这么写。可以用的理由是另一条：它们**量出来的分辨力是真的**（七页手写样张
# 0/7，引擎自排 9/10），且判据是 `info` 不进分，所以一个新造常数不会悄悄改动任何页的
# 判决。等它要进分或进闸门时，这两个数必须先变成实测值。
TIMID_TYPE_SHARE = 0.10
TIMID_SHAPE_SHARE = 0.18

# How much of a slot's own cell a number block may miss and still be read as "in that
# column". The margin exists so a block straddling the boundary between two columns is
# not silently counted as both; 8% is the brief's number and it is generous enough that
# flush-left type in its own column is inside, and tight enough that a block one column
# over is outside.
COLUMN_EDGE_MARGIN = 0.08

# How far outside the plot band a mark may sit before it is off the scale, in points.
# One point, not zero: a mark drawn *on* the band's edge is a legal reading — the
# domain maximum and the domain minimum are drawn exactly there — so the test has to
# admit the boundary and exclude everything past it. A tenth of a point of rounding
# slack is included because the geometry is emitted at two decimals.
OFFSCALE_TOLERANCE = 1.0

# Information load is not a single number: a Type D explainer page is *supposed*
# to carry far more than a Type A visual page. Applying one budget to both either
# starves the explainer or scolds the cover, so each density type gets its own.
#
# The counts are deliberately generous for C/D: a ledger or a ladder emits one
# text box per cell, and that is the *right* structure for tabular content — one
# box holding twelve cells would be unmaintainable in PowerPoint. What matters is
# whether a reader can find the hierarchy, which the size-ladder checks measure.
DENSITY_BUDGET = {
    'A': {'maxText': 8, 'maxSizes': 5, 'maxElements': 26, 'minText': 1,
          'maxCoverage': 0.94, 'maxChars': 260},
    'B': {'maxText': 16, 'maxSizes': 6, 'maxElements': 40, 'minText': 3,
          'maxCoverage': 0.82, 'maxChars': 620},
    'C': {'maxText': 30, 'maxSizes': 7, 'maxElements': 70, 'minText': 3,
          'maxCoverage': 0.86, 'maxChars': 1100},
    'D': {'maxText': 30, 'maxSizes': 7, 'maxElements': 90, 'minText': 3,
          'maxCoverage': 0.88, 'maxChars': 1200},
}

# A dense page is not excused from clarity: it must still show a readable
# hierarchy. So the size ladder is checked against these, not against a global max.


@dataclass
class Finding:
    code: str
    severity: str
    page: str
    message: str
    fix: str = ''
    evidence: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        data = asdict(self)
        data['severity_rank'] = SEVERITY_ORDER.get(self.severity, 9)
        return data


@dataclass
class PageAudit:
    page: str
    role: str
    findings: list[Finding] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            'page': self.page,
            'role': self.role,
            'findings': [finding.as_dict() for finding in self.findings],
            'metrics': self.metrics,
        }


# --------------------------------------------------------------- helpers ---

def _overlap_area(a: Element, b: Element) -> float:
    ax0, ay0, ax1, ay1 = a.bounds()
    bx0, by0, bx1, by1 = b.bounds()
    dx = min(ax1, bx1) - max(ax0, bx0)
    dy = min(ay1, by1) - max(ay0, by0)
    return dx * dy if dx > 0 and dy > 0 else 0.0




def _page_background(page: Page, dna) -> str:
    bg = page.background or {}
    colour = bg.get('color') or bg.get('fill') or dna.background
    if isinstance(colour, dict):
        return dna.background
    return dna.color(str(colour))


# ----------------------------------------------------------------- tests ---

def _check_text(page: Page, dna, measurements: dict, audit: PageAudit) -> None:
    for element in page.elements:
        if element.kind != 'text':
            continue
        measured = measurements.get(id(element)) or {}
        if not measured:
            continue
        size = float(element.raw.get('size') or 24)
        vertical = str(element.raw.get('vertical') or '') in (
            'vert', 'vert270', 'eaVert', 'wordArtVert')
        if measured.get('overflowY'):
            over = measured['height'] - measured.get('usable', (0, element.h))[1]
            audit.findings.append(Finding(
                code='text-overflow-y', severity='blocker', page=page.label(),
                message=(f'文字在{"横向" if vertical else "纵向"}溢出 {over:.0f}px'
                         f'（{element.label()}，字号 {size:.0f}）'),
                fix='加大文本框、减少文字、降低字号，或设置 "autofit": "shrink"',
                evidence={'height': round(measured['height'], 1),
                          'box': round(element.h if not vertical else element.w, 1),
                          'lines': measured.get('lineCount')},
            ))
        if measured.get('overflowX'):
            audit.findings.append(Finding(
                code='text-overflow-x', severity='major', page=page.label(),
                message=(f'单行宽度超过文本框（{element.label()}）：'
                         f'{measured.get("widestLine", 0):.0f}px > '
                         f'{element.w if not vertical else element.h:.0f}px'),
                fix='加宽文本框、拆成两段、或降低字号/字距',
                evidence={'widest': round(measured.get('widestLine', 0), 1),
                          'box': round(element.w if not vertical else element.h, 1)},
            ))
        # orphan single character lines read as a typesetting error
        lines = measured.get('lines') or []
        if len(lines) >= 2 and len(lines[-1].strip()) == 1 and size >= 18:
            audit.findings.append(Finding(
                code='widow-line', severity='minor', page=page.label(),
                message=f'末行只剩一个字（{element.label()}），排版断行不佳',
                fix='微调文本框宽度或改写文案，避免孤字成行',
            ))
        if size < 9:
            audit.findings.append(Finding(
                code='type-too-small', severity='minor', page=page.label(),
                message=f'字号 {size:.0f}px 低于投影可读下限',
                fix='放大到 12px 以上，或把细节移到备注/附录',
            ))


def _text_is_covered(page: Page, text: Element, other: Element) -> bool:
    """True when an opaque shape sits *on top of* the text and hides it.

    A caption under a ring, a title crossing a photo, a note inside an arc: those
    are deliberate compositions and are already declared with ``allowOverlap``.
    But an opaque filled shape stacked above a text box genuinely erases it, and
    that is worth blocking — regardless of which order the author listed them in.
    """
    if other.kind not in ('rect', 'ellipse', 'polygon', 'path', 'image', 'frame'):
        return False
    fill = other.raw.get('fill')
    if other.kind == 'image':
        opaque = True
    elif other.kind == 'path' and not isinstance(fill, dict):
        # A path is a line, not a surface: the glyphs show through the gaps between
        # its own ink, so it cannot hide a sentence. Whether it *crosses* one is a
        # different question, answered by _check_rule_crossing.
        opaque = False
    elif isinstance(fill, dict):
        if fill.get('none'):
            opaque = False
        elif 'gradient' in fill:
            stops = [s for s in (fill.get('gradient') or []) if isinstance(s, dict)]
            opaque = bool(stops) and min(float(s.get('opacity', 100)) for s in stops) > 55
        else:
            opaque = float(fill.get('opacity', 100)) > 55
    elif isinstance(fill, str):
        opaque = True
    else:
        opaque = other.raw.get('fill') is None and other.kind not in ('frame',)
    if not opaque:
        return False
    # the shape must paint after the text to actually cover it
    return page.elements.index(other) > page.elements.index(text)


def _line_boxes(element: Element, dna, measurements: dict) -> list[tuple[float, float, float, float]]:
    """The rectangle each rendered line of a text element actually inks.

    A text box is not one object on the page — it is a stack of line boxes, and a
    reader collides with the lines, not with the box. Using the declared box for
    both axes produces both errors at once: two blocks can share 66% of their
    rectangles while only their last lines touch, and a short heading can sit in
    the same row as a callout on the far right without ever being near it.
    """
    if element.kind != 'text':
        return []
    raw = element.raw
    measured = measurements.get(id(element)) or {}
    lines = list(measured.get('lines') or [])
    if not lines:
        text = str(raw.get('text') or '')
        lines = text.split('\n') if text else ['']
    sizes = [float(run.get('size') or 0)
             for paragraph in (raw.get('runs') or [])
             for run in (paragraph if isinstance(paragraph, list) else [paragraph])
             if isinstance(run, dict)]
    size = max(sizes + [float(raw.get('size') or 0)]) or 12.0
    family = str(raw.get('font') or dna.font('body'))
    advance = float(raw.get('lineHeight') or 1.0)
    tracking = float(raw.get('tracking') or 0.0)
    bold = str(raw.get('weight') or '').lower() in ('bold', 'heavy', 'black')
    leading = line_height(family, size) * advance
    inset = float(raw.get('inset') or 0)
    top = element.y + inset
    align = str(raw.get('align') or 'left').lower()

    # A line is not always one size. `280` at 210px beside a small `×` at 58px is a
    # single line made of two runs, and measuring it as one 210px string inflates
    # the ink box by 105pt — enough to make a numeral intersect its neighbour on a
    # page where the two are visibly far apart. So when runs are declared, each
    # line's width is the sum of its runs at their own sizes.
    run_sizes = {}
    if isinstance(raw.get('runs'), list) and raw.get('runs'):
        for paragraph in raw['runs']:
            entry = paragraph if isinstance(paragraph, list) else [paragraph]
            text_of = ''.join(str(run.get('text') or '') for run in entry
                              if isinstance(run, dict))
            width_of = 0.0
            largest = 0.0
            for run in entry:
                if not isinstance(run, dict):
                    continue
                run_size = float(run.get('size') or size)
                run_track = float(run.get('tracking') or 0.0)
                run_family = str(run.get('font') or family)
                run_bold = str(run.get('weight') or '').lower() in ('bold', 'heavy', 'black')
                largest = max(largest, run_size)
                width_of += text_width(str(run.get('text') or ''), run_family,
                                       run_size, run_bold, run_track)
            run_sizes[text_of] = (width_of, largest)

    boxes = []
    for index, line in enumerate(lines):
        # measure the ink, not the box: a 40-char heading in a 876pt column ends
        # after 40 chars, and everything to its right is empty
        if line in run_sizes:
            ink, line_size = run_sizes[line]
            leading_for_line = line_height(family, line_size) * advance
        else:
            ink = text_width(line, family, size, bold, tracking) if line else 0.0
            leading_for_line = leading
        ink = min(ink, element.w - inset * 2) if element.w else ink
        if align in ('right',):
            x0 = element.x + element.w - inset - ink
        elif align in ('center', 'centre'):
            x0 = element.x + (element.w - ink) / 2.0
        else:
            x0 = element.x + inset
        top_line = top + index * leading_for_line
        boxes.append((x0, top_line, x0 + ink, top_line + leading_for_line))
    return boxes


def _ink_is_visible(element: Element, page: Page, dna) -> bool:
    """Whether this text is actually painted in a colour that reads on its ground.

    Two statements can only be "printed over each other" if both of them are printed
    at all. A 210pt numeral set in the page's own background colour is a plate: it
    contributes shape to the page and no words, and it is meant to be overlapped by
    whatever sits on top of it. Counting it as a collision reports the technique as
    the defect.

    The test is the same one the contrast check uses — declared ink against declared
    ground — so an invisible numeral is caught here for the same reason it fails
    there, rather than by a second, differently-tuned rule.
    """
    ink = _declared_ink(element, dna)
    if not ink:
        return True                    # nothing declared: assume painted
    background = _page_background(page, dna)
    try:
        return contrast_ratio(ink, background) >= 1.35
    except Exception:                  # noqa: BLE001 — colour parsing is best effort
        return True


def _check_mark_text(page: Page, dna, measurements: dict, audit: PageAudit) -> None:
    """A value-carrying mark's own rectangle printed through a line of type.

    **This is `text-collision`'s coverage widened, not a 105th code.** The Director's
    T0 says so in as many words: "扩展 `text-collision` / `rule-crosses-text` 的覆盖：
    标记矩形 × 任何文本行盒，含跨 figure 组合；decorative 不豁免。码数仍 104。" So the
    finding is emitted as `text-collision` — it is the same defect (type is printed
    over and cannot be read), only the second object is a filled mark rather than a
    second text block.

    **The hole this closes.** Three checks cover an overlap on this page and each one
    skips exactly the pair that matters:

    * `text-collision` compares text against text;
    * `rule-crosses-text` compares a *stroke* against text;
    * `element-overlap` compares anything against anything — and its very first guard
      is ``allowOverlap``, which every mark sets, because a bar's label is drawn
      *inside* the bar and an interval band is drawn *round* its tick. So the guard
      that makes the technique legal also makes the defect invisible.

    On p06b the second figure's first bar printed through the first figure's scale
    title: ``benchmark-scale-scale-title`` at x 56–238, y 496.6–509.3, and
    ``p06b-pp-bar-01`` at x 56–842, y 501.1–517.1 — an 8.2pt stripe of the title's own
    line box behind a filled rectangle. Every audit from round 9 to 13 was green on
    that page. The eye was not.

    **What is exempt, and why it is not a loophole.** A text bound to the mark it sits
    on — ``forNode`` equal to the mark's ``nodeId`` and ``forSlot`` to its
    ``markIndex`` — *is that mark's label*: `_render_bar` places it inside the bar on
    purpose, and calling that a collision would report the technique as the defect.
    The exemption is a *binding*, not a flag: the mark must state which node and slot
    it is, and the text must state the same two. An author cannot reach this exemption
    by setting `allowOverlap` — that is the flag this check deliberately ignores.

    ``decorative`` is not consulted, for the reason `rule-crosses-text` gives: a
    decoration that makes a number unreadable is still an unreadable number.

    Severity is measured in the type's own em, like the text×text half: half an em or
    more of the line box behind a filled mark is a `blocker` (the glyphs are literally
    covered), less is a `major` (two objects printed into one another).
    """
    marks = [element for element in page.elements if _is_value_mark(element)]
    if not marks:
        return
    texts = [element for element in page.elements if element.kind == 'text']
    for mark in marks:
        mx0, my0, mx1, my1 = mark.bounds()
        for text in texts:
            if _bound_to_mark(text, mark):
                continue
            if not _ink_is_visible(text, page, dna):
                continue
            boxes = _line_boxes(text, dna, measurements)
            worst = 0.0
            worst_pair = None
            worst_box = None
            for index, (tx0, ty0, tx1, ty1) in enumerate(boxes):
                dy = min(my1, ty1) - max(my0, ty0)
                dx = min(mx1, tx1) - max(mx0, tx0)
                if dx <= 0 or dy <= 0:
                    continue
                if dy > worst:
                    worst = dy
                    worst_pair = index
                    worst_box = (tx0, ty0, tx1, ty1)
            if worst_pair is None:
                continue
            size = float(text.raw.get('size') or 0)
            em = size or max(1.0, (worst_box[3] - worst_box[1]))
            share = worst / em if em else 0.0
            audit.findings.append(Finding(
                code='text-collision',
                severity='blocker' if share >= 0.5 else 'major',
                page=page.label(),
                message=(f'{mark.label()} 的标记矩形压住 {text.label()} 的第 '
                         f'{worst_pair + 1} 行 {worst:.1f}pt（{share * 100:.0f}% 字身），'
                         f'被填充色盖住的字读不出来'),
                fix=('把这个文本移出标记矩形，或缩短标记的长度/高度；'
                     '若这段文字确实是该标记的标注，把它绑到标记上：文字的 '
                     '"forNode"/"forSlot" 要与标记的 "nodeId"/"markIndex" 相同。'
                     '标记自带的 "allowOverlap" 不豁免这一条'),
                evidence={'mark': mark.label(), 'text': text.label(),
                          'markFigure': mark.raw.get('figureId') or '',
                          'textFigure': text.raw.get('figureId') or '',
                          'line': worst_pair,
                          'overlap': round(worst, 2),
                          'em': round(em, 2),
                          'shareOfEm': round(share, 3),
                          'markBox': [round(v, 2) for v in (mx0, my0, mx1, my1)],
                          'lineBox': [round(v, 2) for v in worst_box]},
            ))


def _is_value_mark(element: Element) -> bool:
    """A shape whose geometry carries a value — the same test `benchmark` uses.

    A ghost bar (a before-value outline) is excluded: it is `{none: true}` with a
    hairline, so nothing is filled and nothing is hidden. An interval band is
    included even though ``markValue`` is ``None``, because it is a *filled* band
    standing for an unknown range and it covers type exactly as a bar does.
    """
    if element.kind in ('text', 'number'):
        return False
    raw = element.raw
    if raw.get('markGhost'):
        return False
    return (raw.get('markIndex') is not None
            or raw.get('markInterval') is not None
            or raw.get('barWeight') is not None)


def _bound_to_mark(text: Element, mark: Element) -> bool:
    """Whether this text is *this mark's own label*, by declaration on both sides.

    Both halves must be stated. A text that merely sits on a mark without naming the
    node and slot it labels is an accident, not a binding — and the whole point of
    round 14's T1 is that positional coincidence must not be mistaken for identity.
    """
    node = mark.raw.get('nodeId')
    slot = mark.raw.get('markIndex')
    if node is None or slot is None:
        return False
    return (str(text.raw.get('forNode') or '') == str(node)
            and text.raw.get('forSlot') == slot)


_FORCED_WRAP_MAX_CHARS = 12


def _check_forced_wrap(page: Page, dna, measurements: dict, audit: PageAudit) -> None:
    """A short unbroken string that the box forced onto two lines.

    **A single word that wrapped is never a typographic decision — it is a box a character
    too narrow.** Both defects found by the 2026-12-02 experiment runs had this one cause,
    and only their symptoms were ever reported:

    - 实验4 p01 set `0.48%` at 250px inside a 700px box. It broke after `0.`, the second
      line ran off the canvas, and the line drawn under the number cut through it. `check`
      said "a rule crosses text" (×2) and "this layer leaves the canvas" — all true, all
      downstream, none of them the thing to fix.
    - 实验4 p09 set `1.9` at 200px inside a 216px box, and the `9` printed through the
      sentence below it.

    The signal is narrow on purpose: **no whitespace and no authored break, twelve
    characters or fewer, two or more rendered lines, and not a CJK-only string.** A space
    is a boundary the author chose. A CJK-only string can break between any two characters,
    and stacking 「抽」「检」 down a column is a real move — so 「抽检覆盖率」 in a 60px box is
    five lines by design, while `0.48%` and `1.9` have no boundary to break at and can only
    have been broken by arithmetic.
    """
    for element in page.elements:
        if element.kind not in ('text', 'number') or element.decorative:
            continue
        text = _block_text(element.raw).strip()
        if not text or len(text) > _FORCED_WRAP_MAX_CHARS:
            continue
        if any(char.isspace() for char in text):
            continue
        if all('\u4e00' <= char <= '\u9fff' for char in text):
            continue
        lines = _line_boxes(element, dna, measurements)
        if len(lines) < 2:
            continue
        width = float(element.w)
        audit.findings.append(Finding(
            code='text-forced-wrap', severity='major', page=page.label(),
            message=(f'「{text}」是一串连续的字，被 {width:.0f}px 的盒子折成了 {len(lines)} 行'
                     f'——第二行会压到它下面的东西'),
            fix=('把这一层的 w 加宽到容得下整串字（字号不变），或者把 size 调小到放得下。'
                 '不要靠加换行去凑：换了行之后第二行的高度是引擎算的，不是你量的'),
            evidence={'text': text, 'w': round(width, 1),
                      'size': float(element.raw.get('size') or 0), 'lines': len(lines)},
        ))


def _check_text_collision(page: Page, dna, measurements: dict, audit: PageAudit) -> None:
    """Two text blocks setting type on top of each other.

    ``_check_overlap`` dispatches on "one of these is a shape". When both elements
    are text it hands the pair to ``_text_is_covered``, which answers "is the text
    hidden behind an opaque fill" — and a text box is not an opaque fill, so the
    whole pair is dropped. That is how a 66% collision went unreported: the check
    never reached its own threshold.

    The fix is to stop asking about covering and start asking about *interleaving*:
    if one line box of A intersects one line box of B, the two blocks are sharing a
    baseline grid and the reader sees one illegible smear.
    """
    texts = [element for element in page.elements if element.kind == 'text']
    for index, first in enumerate(texts):
        for second in texts[index + 1:]:
            # **`allowOverlap` is a blunt instrument, and being blunt is how it hid a real
            # defect.** 实验4's p09 set seven text layers on a scrimmed photograph and
            # declared `allowOverlap` on them — which is exactly what the flag is for,
            # because the skill asks for 「字压图」. The same flag then also excused
            # `big`「1.9」 colliding with `say` under it: a 200px number in a 216px box
            # wrapped to two lines, and the second line printed through the sentence.
            # Nothing reported it, on the best page in the book.
            #
            # So the declaration still prevents a veto — but text-against-text is never
            # the pair the flag was written for (the skill lists 字压图 / 图压块 / 块压线
            # and never 字压字). It is downgraded to `minor` instead of being dropped:
            # either the layering is deliberate, or a line wrapped where nobody looked.
            declared = bool(first.allow_overlap or second.allow_overlap)
            # An invisible numeral is a plate, not a statement: it is meant to be
            # overlapped, and reporting the overlap would report the technique.
            if not _ink_is_visible(first, page, dna):
                continue
            if not _ink_is_visible(second, page, dna):
                continue
            boxes_a = _line_boxes(first, dna, measurements)
            boxes_b = _line_boxes(second, dna, measurements)
            if not boxes_a or not boxes_b:
                continue
            worst = 0.0
            worst_vertical = 0.0
            worst_pair = (0, 0)
            for i, (ax0, ay0, ax1, ay1) in enumerate(boxes_a):
                for j, (bx0, by0, bx1, by1) in enumerate(boxes_b):
                    dx = min(ax1, bx1) - max(ax0, bx0)
                    dy = min(ay1, by1) - max(ay0, by0)
                    if dx <= 0 or dy <= 0:
                        continue
                    area = dx * dy
                    if area > worst:
                        worst = area
                        worst_vertical = dy
                        worst_pair = (i, j)
            if worst <= 0:
                continue
            # Two statements cannot share ink. How bad it is depends on how much of
            # a letterform the shared band swallows, measured in em of the type
            # itself: at single spacing one line's letters occupy roughly one em, so
            # two line boxes that share more than half an em have the lower line's
            # ascenders standing inside the upper line's x-height band — the words
            # are literally printed over each other. Less than that is two blocks
            # set tighter than one leading: a defect, but a legible one.
            size_a = float(first.raw.get('size') or 0)
            size_b = float(second.raw.get('size') or 0)
            em = min(size_a, size_b) or min(boxes_a[0][3] - boxes_a[0][1],
                                            boxes_b[0][3] - boxes_b[0][1])
            if declared:
                severity = 'minor'
            elif worst_vertical >= 0.5 * em:
                severity = 'blocker'
            else:
                severity = 'major'
            share = worst_vertical / em if em else 0.0
            if declared:
                message = (f'{first.label()} 与 {second.label()} 的行盒相叠 '
                           f'{worst_vertical:.1f}pt（{share * 100:.0f}% 字身）；'
                           f'两层都声明了 allowOverlap，所以不阻断——但两段文字相叠'
                           f'要么是你故意的，要么是一行折成了两行')
                fix = ('故意的就无视这条。若这一层本该只有一行，是盒子太窄把字折到了'
                       '第二行，把它加宽到容得下那一行')
            else:
                message = (f'{first.label()} 与 {second.label()} 的行盒相叠 '
                           f'{worst_vertical:.1f}pt（{share * 100:.0f}% 字身），两段文字叠印')
                fix = '错开垂直位置或缩短其中一段；若是有意的叠压，给其中一个元素加 "allowOverlap": true'
            audit.findings.append(Finding(
                code='text-collision', severity=severity, page=page.label(),
                message=message,
                fix=fix,
                evidence={'a': first.label(), 'b': second.label(),
                          'lineA': worst_pair[0], 'lineB': worst_pair[1],
                          'overlap': round(worst_vertical, 2),
                          'em': round(em, 2),
                          'shareOfEm': round(share, 3)},
            ))


def _stroke_points(element: Element) -> list[tuple[float, float]]:
    """Sample the actual path a stroke follows, in page coordinates.

    A path carries its vertices; a rule drawn as a rectangle carries none, so its
    centre line is reconstructed from the box. Reconstructing the *centre line* and
    not the outline is the point: a 1.2pt rule occupies the middle of its box, and
    treating the box as the ink would make every rule "touch" the eight points of
    padding around it.
    """
    kind = element.kind
    raw = element.raw
    if kind == 'line':
        x1 = raw.get('x2')
        y1 = raw.get('y2')
        if x1 is None or y1 is None:
            return []
        return [(element.x, element.y), (float(x1), float(y1))]
    if kind in ('rect', 'frame'):
        if element.h <= element.w:
            mid = element.y + element.h / 2.0
            return [(element.x, mid), (element.x + element.w, mid)]
        mid = element.x + element.w / 2.0
        return [(mid, element.y), (mid, element.y + element.h)]
    commands = raw.get('commands') or []
    points = []
    for command in commands:
        if not isinstance(command, dict):
            continue
        try:
            points.append((float(command.get('x')), float(command.get('y'))))
        except (TypeError, ValueError):
            continue
    return points


def _stroke_hits(element: Element, box: tuple[float, float, float, float]) -> bool:
    """Whether a stroke passes through ``box`` — sampled, because a bbox lies.

    A diagonal axis declares a 1160×260 rectangle; almost none of that area is ink.
    Treating the bbox as the object makes the axis "overlap" every column of text it
    passes under, which is the normal condition of an axis.
    """
    points = _stroke_points(element)
    if len(points) < 2:
        return False
    # A rule has half its own thickness above and below the centre line; a stroke
    # passing within that half-thickness has already touched the glyph.
    half = 0.5 * max(0.5, float(element.raw.get('width') or
                                (min(element.w, element.h) if element.kind in
                                 ('rect', 'frame') else 1.0)))
    x0, y0, x1, y1 = box
    y0 -= half
    y1 += half
    x0 -= half
    x1 += half
    step = 4.0
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        length = max(abs(bx - ax), abs(by - ay))
        count = max(1, int(length / step))
        for index in range(count + 1):
            t = index / count
            px = ax + (bx - ax) * t
            py = ay + (by - ay) * t
            if x0 <= px <= x1 and y0 <= py <= y1:
                return True
    return False


def _stroke_crosses(element: Element, dna) -> bool:
    """A drawn line rather than a filled area: a rule, an axis, an underline.

    A rule is not always authored as a ``path``. The commonest way to draw a hairline
    in PowerPoint is a rectangle one or two points thick, and that is a stroke in
    every sense that matters to a reader — it has no interior, it covers no type, and
    it cuts glyphs it passes through. Recognising only ``path`` and ``line`` meant a
    rect-drawn rule went unnoticed by the crossing test and was reported by the
    overlap test instead, as if it were an opaque box erasing a sentence.

    The threshold is physical: a shape thinner than a glyph is a line, because there
    is no room inside it for anything to be *filled*.
    """
    if element.kind in ('line', 'path'):
        raw = element.raw
        if element.kind == 'path' and (raw.get('commands') or raw.get('fill')):
            return bool(raw.get('commands'))
        fill = raw.get('fill')
        filled = isinstance(fill, dict) and not fill.get('none') and (
            'color' in fill or 'gradient' in fill)
        return (not filled) and (raw.get('stroke') is not None or raw.get('color') is not None)
    if element.kind in ('rect', 'frame'):
        # A rectangle whose short side is under one glyph width has no interior.
        thinnest = min(element.w, element.h)
        return thinnest <= glyph_width(element, dna, fallback_size=12.0)
    return False


def _check_rule_crossing(page: Page, dna, measurements: dict, audit: PageAudit) -> None:
    """A hairline drawn straight through a line of type.

    Z-order is the wrong question here. When a stroke paints first and text paints
    over it the covering test is satisfied — the glyphs are on top — yet a 1pt line
    still runs through the counters and bowls of every letter it passes, and the
    reader sees a sentence with a slash through it. Ink is transparent, so
    "on top" does not mean "unharmed".

    The stroke must actually pass through the line's ink, sampled along the path:
    a diagonal axis declares a 1160×260 rectangle, and judging by that rectangle
    would accuse every column it passes under, which is the normal condition of
    an axis. ``decorative`` is not consulted — a decoration that makes a sentence
    unreadable is still a broken sentence.
    """
    texts = [element for element in page.elements if element.kind == 'text']
    for rule in page.elements:
        if not _stroke_crosses(rule, dna):
            continue
        touched = []
        for text in texts:
            if text.allow_overlap:
                continue
            hits = [box for box in _line_boxes(text, dna, measurements)
                    if _stroke_hits(rule, box)]
            if hits:
                touched.append((text, hits))
        if not touched:
            continue
        total = sum(len(hits) for _, hits in touched)
        audit.findings.append(Finding(
            code='rule-crosses-text', severity='blocker', page=page.label(),
            message=(f'{rule.label()} 穿过 {total} 行文字'
                     f'（{"、".join(text.label() for text, _ in touched[:3])}），笔画被切断'),
            fix='把线缩短到文字之外，或把文字移出线的路径；装饰元素不豁免压字',
            evidence={'rule': rule.label(),
                      'texts': [text.label() for text, _ in touched],
                      'lines': total},
        ))


def _check_container(page: Page, audit: PageAudit) -> None:
    """Content that left the column it was authored into.

    A column is a promise about where content may live. Wrapping to the column
    width is allowed; spilling past it is not, because the space on the other side
    already belongs to the next column. The declared width cannot answer this —
    a bar label is *measured* against its bar and then clamped, so after the clamp
    it always fits its own box while hanging over its neighbour.
    """
    for element in page.elements:
        frame = element.raw.get('columnFrame')
        if not frame or len(frame) != 2:
            continue
        if element.raw.get('fullBleed') or element.raw.get('allowColumnOverflow'):
            continue
        if element.raw.get('bleed'):
            continue
        # A column's own scaffolding — its rule, its axis curve — is authored to the
        # column's optical edge, not its measure, and it carries no content a reader
        # could lose. This exemption is about *what the element is* (ink with no
        # words in it), not about a flag the author set: a decorative element that
        # holds text is still text, and the text is still mis-framed.
        if element.decorative and element.kind != 'text':
            continue
        # A group's reach is the union of its children. Its own declared box is a
        # cache, and a stale cache must not be allowed to generate a second,
        # misleading finding on top of the stale-bbox report.
        if element.kind == 'group' and element.children:
            reach = (min(child.x for child in element.children),
                     min(child.y for child in element.children),
                     max(child.x + child.w for child in element.children),
                     max(child.y + child.h for child in element.children))
        else:
            reach = element.bounds()
        col_x, col_w = float(frame[0]), float(frame[1])
        over_left = col_x - reach[0]
        over_right = reach[2] - (col_x + col_w)
        worst = max(over_left, over_right)
        if worst <= 0.5:
            continue
        # A vertical hairline is the column rule itself, drawn *between* columns.
        if element.kind == 'rect' and element.w <= 2.0:
            continue
        audit.findings.append(Finding(
            code='column-overflow', severity='major', page=page.label(),
            message=(f'{element.label()} 越出所属栏 {worst:.1f}pt'
                     f'（栏 {col_x:.0f}–{col_x + col_w:.0f}，元素 '
                     f'{reach[0]:.0f}–{reach[2]:.0f}）'),
            fix='把元素收进本栏宽度，或显式声明 "allowColumnOverflow": true 表示有意跨栏',
            evidence={'element': element.label(),
                      'column': [round(col_x, 1), round(col_w, 1)],
                      'elementBounds': [round(reach[0], 1), round(reach[2], 1)],
                      'overflow': round(worst, 2)},
        ))


def _bar_strips(page: Page) -> dict[str, list[Element]]:
    """Group bar segments into strips: one baseline, one declared measure.

    Identity comes from the geometry, not from a name: segments of one strip sit on
    the same ``y`` and share one usable measure. Two different strips on the same
    page are allowed to share a ``y`` only if they do not share the measure, so the
    key is the pair rather than either alone.
    """
    strips: dict[tuple, list[Element]] = {}
    for element in page.elements:
        raw = element.raw
        if raw.get('barStrip') is None:
            continue
        usable = raw.get('barUsable')
        key = (round(float(element.y), 1), round(float(usable or 0.0), 1),
               str(raw.get('barStrip')))
        strips.setdefault(key, []).append(element)
    return {f'y{y:.1f}': sorted(members,
                                key=lambda el: int(el.raw.get('barIndex') or 0))
            for (y, _usable, _name), members in strips.items()}


def _strip_profile(members: list[Element]) -> dict:
    """One strip described by what it draws and what it claims.

    ``filled`` is the **cumulative filled extent**: the total width of the segments
    that are painted, which is where the fill visibly stops. It is not the last
    segment's width (a stacked strip's last segment is the smallest one, not the
    end of the bar) and not the outer bounding box (which is the full measure on
    every strip by construction, and so compares 1.000 against 1.000 forever).
    """
    filled = 0.0
    for element in members:
        fill = element.raw.get('fill')
        is_ghost = isinstance(fill, dict) and fill.get('none')
        if is_ghost:
            continue
        filled += element.w
    values = [float(el.raw.get('barWeight') or 0.0) for el in members]
    return {
        'filled': filled,
        'value': sum(values),
        'members': members,
        'usable': float(members[0].raw.get('barUsable') or 0.0),
        'dimension': _strip_dimension(members),
        'ghosts': [el for el in members
                   if isinstance(el.raw.get('fill'), dict) and el.raw['fill'].get('none')],
    }


def _strip_dimension(members: list[Element]) -> str | None:
    """The declared dimension of a strip's numbers, or None when undeclared.

    An undeclared strip is *not* excluded: the page drew it at the same measure, in
    the same style, one under another, and that arrangement is the assertion that
    the numbers belong to one series. The ratio test then holds the page to its own
    assertion. Declaring two different dimensions is how an author says "do not
    compare these", and that declaration is honoured.
    """
    for element in members:
        raw = element.raw
        for key in ('barUnit', 'unit'):
            value = raw.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _check_bars(page: Page, audit: PageAudit) -> None:
    """Bar length must be proportional to bar value, across strips on one page.

    The structural relation: several strips drawn at one measure, in one style, one
    under another, are a single series, and in a single series the ratio of two
    drawn lengths equals the ratio of the two values they stand for. Two strips
    that were each normalised against their own total cannot satisfy this unless
    their totals were equal — which is exactly the defect: 71.7 / 48.9 / 18.8 drawn
    as three near-equal bars tells the reader the opposite of what the numbers say.

    Threshold: 2% of the value ratio — a physical quantity (a ratio of two ratios),
    not a width percentage. 2% of a 3.8:1 ratio is 0.076, which on a 700pt measure
    is about 53pt: an error that is unambiguously visible.

    What is *not* tested: two segments inside one strip. A strip that normalises
    against its own total maps its segments onto a total it also chose, so their
    ratio is an identity — testing it produces a pass no matter what was drawn.
    """
    strips = _bar_strips(page)
    if len(strips) < 2:
        return

    profiles = {key: _strip_profile(members) for key, members in strips.items()}
    # Only strips drawn at one measure are comparable: a 200pt strip and a 700pt
    # strip are different instruments, not two readings of one scale.
    by_measure: dict[float, list[str]] = {}
    for key, profile in profiles.items():
        by_measure.setdefault(round(profile['usable'], 1), []).append(key)

    TOLERANCE = 0.02
    for usable, keys in by_measure.items():
        if len(keys) < 2:
            continue
        ordered = sorted(keys, key=lambda k: profiles[k]['value'], reverse=True)
        # Compare every pair against the largest strip rather than against each
        # other: N strips with one shared scale have one error, not N(N-1)/2 of
        # them, and reporting the same defect three times just triples its weight
        # in a score that is meant to count distinct problems.
        reference = profiles[ordered[0]]
        bad = []
        for key in ordered[1:]:
            profile = profiles[key]
            if (reference['dimension'] and profile['dimension']
                    and reference['dimension'] != profile['dimension']):
                continue        # the page declared these incomparable
            if reference['value'] <= 0 or profile['value'] <= 0:
                continue
            if reference['filled'] <= 0 or profile['filled'] <= 0:
                continue
            value_ratio = reference['value'] / profile['value']
            length_ratio = reference['filled'] / profile['filled']
            error = abs(length_ratio - value_ratio) / value_ratio
            if error <= TOLERANCE:
                continue
            bad.append((key, value_ratio, length_ratio, error))
        if not bad:
            continue
        worst = max(bad, key=lambda item: item[3])
        audited = [ordered[0]] + [item[0] for item in bad]
        audit.findings.append(Finding(
            code='bars-not-proportional',
            severity='major', page=page.label(),
            message=(f'同为 {usable:.0f}pt 量程的 {len(audited)} 条 strip 是同一组数，'
                     f'其中最坏的一对数值比 {worst[1]:.3f}，'
                     f'填充长度比却是 {worst[2]:.3f}，偏差 {worst[3] * 100:.1f}%'
                     f'（容差 2%）：条长不承载数值'),
            fix='给同页这几条 strip 声明同一个 scale 与 max，让长度比等于数值比；'
                '若它们本来就不同量纲，声明各自的 unit',
            evidence={'strips': audited, 'measure': usable,
                      'tolerance': TOLERANCE,
                      'pairs': [{'against': worst[0], 'valueRatio': round(v, 4),
                                 'lengthRatio': round(l, 4), 'error': round(e, 4)}
                                for k, v, l, e in bad],
                      'filled': {k: round(profiles[k]['filled'], 2) for k in audited},
                      'values': {k: round(profiles[k]['value'], 2) for k in audited}},
        ))

    # A zero value may not be drawn as a sliver: the segment that means "nothing
    # here" is the one segment whose length is not an opinion.
    for key, profile in profiles.items():
        for element, value in zip(profile['members'],
                                  [float(el.raw.get('barWeight') or 0.0)
                                   for el in profile['members']]):
            if abs(value) > 1e-9 or element.w <= 0.5:
                continue
            audit.findings.append(Finding(
                code='bars-zero-baseline', severity='major', page=page.label(),
                message=(f'{element.label()} 的数值为 0，却画了 {element.w:.1f}pt 宽的段：'
                         f'零值被渲染成非零长度'),
                fix='零值必须渲染为零宽，或改用其他方式表达"该年尚无此基准"',
                evidence={'strip': key, 'width': round(element.w, 2)},
            ))

    # A strip whose own caption says the metric did not exist before cannot also
    # draw a "before" segment. The caption must be the one belonging to this strip —
    # a page can carry three strips where one is a two-point change and two are
    # brand-new benchmarks, so reading the whole page would blame all three.
    fresh_words = ('新设', '首年', '尚无', '此前无', '新增基准', '首次发布')
    for key, profile in profiles.items():
        ghosts = [el for el in profile['ghosts'] if el.w > 0.5]
        if not ghosts:
            continue
        strip_bottom = max(el.y + el.h for el in profile['members'])
        strip_x = min(el.x for el in profile['members'])
        nearby = []
        for element in page.elements:
            if element.kind != 'text' or element.raw.get('barStrip') is not None:
                continue
            gap = element.y - strip_bottom
            if not (-4.0 <= gap <= 90.0):
                continue
            if abs(element.x - strip_x) > CANVAS_W * 0.35:
                continue
            nearby.append((gap, element))
        if not nearby:
            continue
        _gap, caption = min(nearby, key=lambda item: item[0])
        text = str(caption.raw.get('text') or '')
        if not any(word in text for word in fresh_words):
            continue
        audit.findings.append(Finding(
            code='bars-fabricated-baseline', severity='major', page=page.label(),
            message=(f'{key} 的说明声明该指标此前不存在（「{text[:24]}」），'
                     f'却画了 {sum(el.w for el in ghosts):.1f}pt 的基线残段'),
            fix='新设指标的起点是 0，基线段必须为零宽；或删掉"新设"的说法',
            evidence={'strip': key, 'caption': text[:60],
                      'ghostWidth': round(sum(el.w for el in ghosts), 2)},
        ))


def _check_figures(page: Page, dna, audit: PageAudit) -> None:
    """What a figure's own proposal promised, held against what the page drew.

    Three checks, and each one is a claim the deck makes about itself:

    * **the scale exists** (``figure-no-scale``). An encoding without an axis is an
      illustration: the reader sees that one mark is larger and cannot see by how
      much, so the figure does not get counted as a data figure at all.
    * **the encoding survived the drawing** (``figure-encoding-mismatch``). The
      values come from the graph, the geometry is derived from them, and then the
      geometry is *measured back*. Anything that moved a mark on the way out — a
      clamp, a nudge, a smoothing pass — shows up here with declared value, recovered
      value and the difference as a share of the domain.
    * **encodings are declared** (``figure-encoding-undeclared`` /
      ``figure-value-typed``). A mark whose meaning is not written down cannot be
      checked, and a constant typed into the deck is exactly the defect this exists
      to remove.
    """
    findings = list(page.raw.get('figureFindings') or [])
    for finding in findings:
        # **The per-figure merge flag has to survive the hop into the audit.**
        #
        # `build_figure` tags the individual rows `merged: true` when one figure alone
        # reaches `POSITIONAL_MERGE_AT`, and `_check_positional_merge` reads that tag to
        # avoid charging the same page a second time. The first version of this hop put
        # every extra key into `evidence` and the page-level check looked for `merged` at
        # the top level, so the tag arrived *nowhere* — a page whose one figure had five
        # reads was charged by `build_figure` **and** again by the page check. Two charges
        # for one cause. The census in `gates.json` is what made it visible
        # (`mergedFindings: 0` on a page with six reads), and the evidence dict is the
        # single place the extra keys live, so both halves read it from there.
        audit.findings.append(Finding(
            code=str(finding.get('code') or 'figure-encoding-undeclared'),
            severity=str(finding.get('severity') or 'blocker'),
            page=page.label(),
            message=str(finding.get('message') or ''),
            fix='values come from the content graph by rule; if a length is adjusted '
                'after the scale computed it, the figure is not drawn to scale',
            evidence={key: value for key, value in finding.items()
                      if key not in ('code', 'severity', 'message')},
        ))

    encodes = [element for element in page.elements
               if (element.raw or {}).get('figureId')]
    if not encodes:
        return
    if not has_scale(page, dna):
        audit.findings.append(Finding(
            code='figure-no-scale', severity='major', page=page.label(),
            message=(f'这一页有 {len(encodes)} 个按数值成比例的标记，却没有标度：'
                     '读者看得出谁更长，看不出长多少'),
            fix='给这张图一条基线 + 至少两个带数字的刻度 + 单位；'
                '没有标度的比例图不计为数据图',
            evidence={'marks': len(encodes)},
        ))
    # A mark that declares a *shared* measure must agree with its neighbours about
    # what that measure is. Two figures on one page drawn to different maxima are
    # two pictures of the same axis; the ratio test in `_check_bars` cannot see it
    # because the strips are grouped by y, so it is checked here by declaration.
    maxima = {}
    for element in encodes:
        raw = element.raw or {}
        figure = str(raw.get('figureId') or '')
        limit = raw.get('barMax')
        if figure and limit is not None:
            maxima.setdefault(figure, set()).add(round(float(limit), 6))
    for figure, limits in maxima.items():
        if len(limits) > 1:
            audit.findings.append(Finding(
                code='figure-domain-mixed', severity='blocker', page=page.label(),
                message=(f'{figure} 的标记用了 {len(limits)} 个不同的量程 '
                         f'{sorted(limits)}：同一个图形内部不能有两把尺子'),
                fix='同一张图的所有标记共用一次 scale-by；'
                    '确实要换尺子就另起一张图并各自画标度',
                evidence={'figure': figure, 'limits': sorted(limits)},
            ))


def _check_column_collision(page: Page, audit: PageAudit) -> None:
    """A big number standing in a figure's column, drawn from a different base.

    This is the first check in the engine that looks *outside* a figure at the page
    around it, and it exists because `figure-domain-mixed` cannot see this defect:
    that check holds one figure's marks to one population, and on p08 it passes —
    all three points really are the same 5000 support agents. The lie is one row
    down, where three big numerals from *three different studies* sit in the same
    three columns. The reader aligns 55% under 「新手」 and concludes the study of
    novices produced 55%; nothing on the page says otherwise.

    Three conditions, all required:

    * the page carries a figure whose marks are laid out **along x** — a ridge's peaks
      or a slope's points. A bar figure stacks its marks down the page, so its marks
      share a left edge and have no column structure at all; that is a stated limit of
      this check, not an oversight (see ``_column_layout``);
    * a **number block** exists: a text layer whose *whole* content is one quantity,
      set at ≥24pt, and *outside* the figure's own y band. A caption about a number is
      a sentence; a number is a block;
    * its centre lands within **8% of a slot width** of that slot's centre.

    Then the question is the claim: does the block declare the same base as the mark?
    Same → silent, because one number shown twice in one column is not a contradiction.
    Different, or undeclared → ``page-figure-column-collision``, major, quoting the
    block, both populations and the x distance.

    **Why 8% of a slot and not "the nearest column".** The number has to be *on* the
    mark's axis — centred under it — for the reader to bind the two. A numeral set
    flush left in its column sits a third of a column away from the mark's centre and
    no reader pairs them; reporting that would make every three-column page over a
    three-point chart illegal, which is most pages. The tolerance is therefore tight
    and literal: it fires when a number was *placed* in the mark's column, which is a
    layout decision, and stays silent when the two grids merely share a rhythm.

    The 8% is a share of the slot's own width — the pitch between neighbouring marks —
    so the same number of points describes a wide six-column chart and a narrow
    three-point one. A single mark has no pitch; its own width stands in.

    ``major`` rather than ``blocker``: the figure itself is honest, and the fix is a
    declaration or a horizontal move, not a redraw. But it is not minor either — the
    page does assert something false, and a reader will read it.

    The block's own base is an **optional** field on the text layer (``population``).
    Optional because most type has no base to declare; the check only asks the
    question where the geometry has already put the two things in one column.
    """
    from .figures import same_population

    marks = [element for element in page.elements
             if (element.raw or {}).get('markIndex') is not None
             and not (element.raw or {}).get('markGhost')
             and (element.raw or {}).get('nodeId')]
    if not marks:
        return

    # One slot per index per figure: a figure may emit a ghost and a vestibule shape
    # for the same slot, and counting both would invent a collision between a mark
    # and itself.
    slots: dict[tuple[str, int], Element] = {}
    for element in marks:
        raw = element.raw or {}
        key = (str(raw.get('figureId') or ''), int(raw.get('markIndex')))
        slots.setdefault(key, element)

    blocks = [element for element in page.elements
              if element.kind == 'text' and _is_number_block(element)]
    if not blocks:
        return

    by_figure: dict[str, dict[int, Element]] = {}
    for (figure, index), element in slots.items():
        by_figure.setdefault(figure, {})[index] = element

    for figure, members in by_figure.items():
        if not _column_layout(members):
            continue
        band = _figure_band(page, figure, members)
        pitch = _slot_pitch(members)
        tolerance = pitch * COLUMN_EDGE_MARGIN
        for block in blocks:
            raw = block.raw or {}
            if band and band[0] - 1.0 <= block.cy <= band[1] + 1.0:
                # Inside the figure's own band is the figure's business; that is
                # `figure-domain-mixed`'s question, not this one.
                continue
            for index, mark in sorted(members.items()):
                delta = block.cx - mark.cx
                if abs(delta) > tolerance:
                    continue
                stated = str(raw.get('population') or '').strip()
                claimed = str((mark.raw or {}).get('population') or '').strip()
                if same_population(stated, claimed):
                    continue
                audit.findings.append(Finding(
                    code='page-figure-column-collision', severity='major',
                    page=page.label(),
                    message=(
                        f'数字块「{_block_text(raw)[:16]}」({block.cx:.0f}) 与 '
                        f'{figure} 第 {index + 1} 列（节点 '
                        f'{(mark.raw or {}).get("nodeId")}，{mark.cx:.0f}）同列，'
                        f'但两者不是同一个总体'
                        f'（数字块：{stated or "未声明"}；标记：{claimed or "未声明"}）'
                        f'—— 读者会把这两个数读成一次比较'),
                    fix=('把数字块水平移出图的列；或给它声明 "population" 并配一条分组'
                         '标题，让读者看得出这是另一套数据；若它们确实是同一个总体，'
                         '把两个 population 写成同一个字符串'),
                    evidence={'figure': figure, 'slot': index,
                              'block': _block_text(raw)[:40],
                              'blockPopulation': stated,
                              'markPopulation': claimed,
                              'deltaX': round(delta, 2),
                              'pitch': round(pitch, 2),
                              'tolerance': round(tolerance, 2)},
                ))
                # One finding per (block, slot) pair. A block that straddles two
                # columns is two claims, and the fix differs per column.
                break


def _column_layout(members: dict[int, Element]) -> bool:
    """Do these marks sit at distinct x positions, so that "a column" means anything?

    A ridge's peaks and a slope's points are spread along the page: each one owns a
    column, and a number printed under that column is a claim about that mark. A bar
    figure's marks are rows, all starting at the same left edge — their x centres
    differ only because the bars are different lengths, which is the *value*, not a
    position. Testing a numeral against a bar's mid-length would pair it with the mark
    whose value happens to be twice as large.

    So the geometric question is asked only where the geometry has columns. The bar
    case — a big number printed beside a row — is a real defect of the same family and
    is **not** covered here; it is listed in the round-8 report's non-coverage rather
    than being answered with a measurement that means something else.
    """
    if len(members) < 2:
        # A single mark has no columns to be in or out of.
        return False
    lefts = {round(element.x, 1) for element in members.values()}
    return len(lefts) > 1


def _is_number_block(element: Element) -> bool:
    """Is this text layer, in its entirety, a single quantity set large?

    "In its entirety" is the load-bearing phrase, and it is why this is a content
    question rather than a size one. A 40pt headline reading 「AI 压平的是产出分布」
    contains no quantity; a 54pt ``55`` beside a 15pt ``%`` is one quantity split
    across two boxes. The threshold is 24pt because below that a number is running
    text — a date in a caption, an index in a list — and the reader does not align
    running text to a chart column.
    """
    raw = element.raw or {}
    size = float(raw.get('size') or 0)
    if size < 24:
        return False
    text = _block_text(raw).strip()
    if not text:
        return False
    compact = text.replace(' ', '')
    if not compact:
        return False
    digits = sum(1 for char in compact if char.isdigit())
    # "±", "+", "%", "×", a decimal point and a CJK magnitude word are all part of a
    # quantity; anything else means the box is a phrase that happens to contain a
    # number. Half the glyphs being digits is the floor — ``55``, ``+84``, ``230 万``,
    # ``1 → 131`` all clear it, ``第 3 季度`` does not.
    if digits / len(compact) < 0.5:
        return False
    return True


def _block_text(raw: dict) -> str:
    """Every word a text layer carries, ``text`` plus any runs, as one string."""
    parts = [str(raw.get('text') or '')]
    for paragraph in raw.get('runs') or []:
        for run in (paragraph if isinstance(paragraph, list) else [paragraph]):
            if isinstance(run, dict) and run.get('text'):
                parts.append(str(run['text']))
    return ' '.join(part for part in parts if part.strip())


def _figure_band(page: Page, figure: str,
                 members: dict[int, Element]) -> tuple[float, float] | None:
    """The y range the figure occupies, marks plus its own furniture.

    Measured from every layer the figure emitted — marks, paths, the scale — because
    a number block that sits between two marks is *inside* the figure as far as the
    reader is concerned, even though it is farther from either mark than 8% of a
    pitch. Only the band's own extent is used, never a declared height: a figure's
    declared measure is what it asked for, and this question is about what it drew.
    """
    tops: list[float] = []
    bottoms: list[float] = []
    for element in page.elements:
        raw = element.raw or {}
        if str(raw.get('figureId') or '') == figure:
            tops.append(element.y)
            bottoms.append(element.y + element.h)
    for element in members.values():
        tops.append(element.y)
        bottoms.append(element.y + element.h)
    if not tops:
        return None
    return (min(tops), max(bottoms))


def _slot_pitch(members: dict[int, Element]) -> float:
    """The distance between neighbouring columns, as the tightest adjacent gap."""
    xs = sorted(element.cx for element in members.values())
    gaps = [right - left for left, right in zip(xs, xs[1:]) if right - left > 1.0]
    if gaps:
        return min(gaps)
    # A single mark has no pitch of its own; the slot is one mark wide, so its own
    # width is the only honest unit to measure 8% against.
    return max(1.0, min(element.w for element in members.values()))


# --------------------------------------------- round 9: the plot boundary --
# Every criterion before this one asked "is this number true". This pair asks a
# different question: **when there is no number, what is the thing on the page saying**.
#
# The answer, in the height channel, is "a number" — there is no other possible answer.
# Every y between the band's top and bottom inverts to a value through the same linear
# map the ticks were placed with, so a mark with no reading cannot be *placed* at all:
# placing it is asserting a quantity. Round 8 tried to solve this by lifting the mark
# clear of the band, which moved the lie rather than removing it. On p08 the ring
# inverted to 45.2 against a measured maximum of 35, so the page said "experienced
# staff improved the most" using the one mark that stands for "nobody measured them".
#
# Two criteria, and they split the problem the way the brief splits it:
#
#   * **position** — `figure-mark-offscale` (blocker): no mark carrying a `markIndex`
#     may sit outside the plot band. This kills every form of "lift it a bit", because
#     whatever the offset, the recovered value is still a number and still larger than
#     anything measured;
#   * **extent** — `figure-unmeasured-range` (blocker): an unread slot has to declare
#     the interval it could occupy, and the drawn band's two edges must invert to that
#     declaration's ends.
#
# Together they move "unknown" out of *position* and into *range*: a position says "it
# is here", a range says "it is between here and here". The height channel can express
# only the first, so the second has to be declared and then verified back out of the
# geometry — which is the same reverse-measurement discipline every other mark obeys.

def _plot_band(page: Page, dna) -> dict | None:
    """The figure's plot band and the map from y back to value, as drawn.

    Read from the elements that already exist rather than from the proposal: the band
    is the extent the *ruler* was drawn over, and the ruler is what the reader measures
    against. ``scaleAxis`` carries the axis line; its top and bottom are the domain's
    maximum and minimum when the axis is vertical, which is every form that uses the
    height channel.

    A horizontal axis (a bar figure) measures along x, so its band is ``None``: "above
    the band" has no meaning for a mark whose value is a length. Those marks are skipped
    rather than judged by a rotated version of the rule — the same limit, stated, that
    ``_column_layout`` carries.
    """
    axis = None
    for element in page.elements:
        raw = element.raw or {}
        if not raw.get('scaleAxis'):
            continue
        # A vertical axis is a hairline taller than it is wide.
        if element.h <= element.w + 0.5:
            continue
        axis = element
        break
    if axis is None:
        return None
    raw = axis.raw or {}
    top = float(axis.y)
    bottom = float(axis.y + axis.h)
    # Which figure's marks this ruler belongs to. A page may carry more than one
    # figure; the axis is emitted with the same prefix as its marks, so the prefix is
    # the join. A ruler with no prefix cannot be attributed, and then no mark is judged
    # against it — silence, not a guess.
    prefix = str(raw.get('name') or '')
    figure = prefix[:-len('-scale-axis')] if prefix.endswith('-scale-axis') else ''
    if not figure:
        return None
    # The domain, from the axis if it carries one and from the ticks otherwise.
    #
    # Reading it only from the ticks was wrong the moment a lattice got snapped to a
    # step: a −5..40 axis walked in twenties is numbered 0 / 20 / 40, so the lowest tick
    # says 0 while the ruler actually starts at −5, and every mark on the page is then
    # mis-measured by a unit of the domain. The axis states its own extent, so it is
    # believed first; the ticks are the fallback for a hand-written page that does not
    # declare one.
    declared_domain = None
    for element in page.elements:
        raw = element.raw or {}
        if not raw.get('scaleAxis'):
            continue
        span = raw.get('scaleDomain')
        if isinstance(span, (list, tuple)) and len(span) == 2:
            declared_domain = (float(span[0]), float(span[1]))
            break
    ticks = []
    for element in page.elements:
        tick_raw = element.raw or {}
        value = tick_raw.get('scaleTick')
        if value is None:
            continue
        name = str(tick_raw.get('name') or '')
        if not name.startswith(figure + '-tick-'):
            continue
        ticks.append((float(element.cy), float(value)))
    if len(ticks) < 2 and declared_domain is None:
        return None
    # Two-point linear fit through the extremes: `value = a + b * cy`. Using the two
    # most extreme ticks rather than least squares keeps this identical to the map the
    # marks were drawn with, and any disagreement between them is what
    # `figure-encoding-mismatch` already reports.
    if declared_domain is not None:
        low, high = declared_domain
        # The map from y to value is still fitted from the ticks when they exist,
        # because that is the map the *marks* were placed with; the declared domain only
        # says what the two ends of the axis line mean.
        if len(ticks) >= 2:
            ticks.sort()
            (y_hi, value_hi), (y_lo, value_lo) = ticks[0], ticks[-1]
            if abs(y_lo - y_hi) < 1e-6:
                return None
            scale = (value_lo - value_hi) / (y_lo - y_hi)
            return {
                'figure': figure, 'top': top, 'bottom': bottom,
                'valueAt': lambda y, y_hi=y_hi, value_hi=value_hi,
                                   scale=scale: value_hi + (float(y) - y_hi) * scale,
                'domain': (min(low, high), max(low, high)),
            }
        span_value = high - low
        per_point = span_value / max(bottom - top, 1e-6)
        return {
            'figure': figure, 'top': top, 'bottom': bottom,
            # value = low + (bottom − y) × units-per-point. Written from the *floor*
            # rather than from the ceiling, so an axis whose minimum is negative
            # inverts correctly: 40 − (bottom − y)·k would return −5.2 for a y that is
            # 45.2 units above a 0-floored axis, and a negative reading is not a
            # reading at all.
            'valueAt': lambda y, bottom=bottom, low=low,
                               per_point=per_point: low + (bottom - float(y)) * per_point,
            'domain': (min(low, high), max(low, high)),
        }
    ticks.sort()
    (y_hi, value_hi), (y_lo, value_lo) = ticks[0], ticks[-1]
    span = y_lo - y_hi
    if abs(span) < 1e-6:
        return None
    return {
        'figure': figure,
        'top': top, 'bottom': bottom,
        'valueAt': lambda y, y_hi=y_hi, value_hi=value_hi,
                           y_lo=y_lo, value_lo=value_lo: value_hi + (
                               (float(y) - y_hi) / (y_lo - y_hi)) * (value_lo - value_hi),
        'domain': (min(value_hi, value_lo), max(value_hi, value_lo)),
    }


def _check_mark_offsets(page: Page, dna, audit: PageAudit) -> None:
    """A mark carrying a value index must be inside the plot band it is measured on.

    This is ``figure-mark-offscale``, and it exists because round 8's fix for the
    unmeasured mark was a *number dressed as a placeholder*. The ring was lifted
    19.5pt above the band, which satisfied "not on the axis" and produced a mark that
    inverts to 45.2 on a 0–40 axis — the largest value on a page about three groups,
    drawn for the group with no value.

    The rule is stated over *position*, not over `markUnmeasured`, and that is
    deliberate. A criterion that only inspected unread marks would leave the general
    defect — any mark nudged off the scale to make room — undetected, and the specific
    case would pass by having been special-cased. What is checked is the invariant:

        a mark that claims a slot on this axis must lie within the axis's extent

    A mark whose *box* extends past the band by more than a point is reported with the
    value its centre inverts to, the band's two ends, and how far out it sits in
    points. Blocker, because the page is not merely imprecise: it states a quantity
    that was never measured, and a reader has no way to tell.

    **One stated limit.** Only vertical bands are measured. A bar figure's marks encode
    their value as a length along x, so "outside the band" would have to mean "longer
    than the axis" — a different question with a different failure mode, and not the
    one this round is about. The reverse check (`figure-encoding-mismatch`) already
    holds bar lengths to their values.
    """
    band = _plot_band(page, dna)
    if band is None:
        return
    for element in page.elements:
        raw = element.raw or {}
        if raw.get('markIndex') is None or raw.get('markGhost'):
            continue
        if str(raw.get('figureId') or '') != band['figure']:
            continue
        # The **centre** is the position: a dot's value is where its middle sits, so
        # that is the y a reader inverts. Judging by the box instead would report a mark
        # drawn exactly on the baseline — centre on the band's edge, half a dot of
        # outline below it — as "below the band", which is not what a reader sees: they
        # see a dot sitting on zero. That case is a *different* defect, and it has its
        # own criterion (`figure-unmeasured-range`: an unread slot may not be drawn as a
        # point at all). One finding, one cause.
        centre = element.cy
        top, bottom = band['top'], band['bottom']
        if top - OFFSCALE_TOLERANCE <= centre <= bottom + OFFSCALE_TOLERANCE:
            continue
        outside = (top - centre) if centre < top else (centre - bottom)
        recovered = band['valueAt'](centre)
        low, high = band['domain']
        where = '上方' if centre < top else '下方'
        audit.findings.append(Finding(
            code='figure-mark-offscale', severity='blocker', page=page.label(),
            message=(
                f'{band["figure"]} 第 {int(raw["markIndex"]) + 1} 个标记（节点 '
                f'{raw.get("nodeId") or "?"}）画在轴带{where} {outside:.1f}pt，'
                f'中心 y={centre:.1f} 反算得 {recovered:.2f}，'
                f'而轴只有 {low:g}–{high:g} —— '
                f'位置本身就是读数，画到带外就等于说「它是 {recovered:.1f}」，'
                f'这个数没有人测过'),
            fix=('没有读数的标记不能靠挪位置解决：位置在高度通道里永远是一个值。'
                 '把它改画成一段区间（proposal 里写 "unmeasuredRanges"，'
                 '两端落在轴内），或者如实把它从图上撤下并说明'),
            evidence={'figure': band['figure'],
                      'slot': int(raw['markIndex']),
                      'node': raw.get('nodeId'),
                      'centreY': round(centre, 2),
                      'bandTop': round(top, 2), 'bandBottom': round(bottom, 2),
                      'outside': round(outside, 2),
                      'recovered': round(recovered, 4),
                      'domain': [low, high],
                      'unmeasured': bool(raw.get('markUnmeasured'))},
        ))


def _check_unread_geometry(page: Page, dna, audit: PageAudit) -> None:
    """An unread mark must span exactly the interval it declared.

    ``figure-unmeasured-range`` has two halves, and this is the geometric one. The
    declaration is refused at parse time when it is missing, inverted, degenerate or
    outside the domain; here the question is whether the *drawn band* means what the
    declaration says. The top edge has to invert to ``hi`` and the bottom edge to
    ``lo``, within the same 0.5% of the domain that every measured mark is held to.

    The band is read from its two end caps, not from its bounding box: a cap is a
    horizontal hairline at exactly one value, whereas the box also contains the spine
    and the stroke widths. Reading the caps is reading the two numbers the page is
    actually pointing at.

    Like the reason check, this runs on the layers — so a band that was drawn with the
    right numbers and then moved by a layout pass is caught, which a declaration-only
    check could never see.
    """
    band = _plot_band(page, dna)
    if band is None:
        return
    caps: dict[int, list[float]] = {}
    marks: dict[int, Element] = {}
    for element in page.elements:
        raw = element.raw or {}
        if str(raw.get('figureId') or '') != band['figure']:
            continue
        # The caps are attributed by `markBandOf`, not by parsing their names: a name
        # is a label, and a criterion that reads a label is a criterion the renderer can
        # satisfy by renaming. The slot is the identity, exactly as it is for a mark.
        if raw.get('markBandEnd') is not None and raw.get('markBandOf') is not None:
            caps.setdefault(int(raw['markBandOf']), []).append(float(element.cy))
        elif raw.get('markIndex') is not None and raw.get('markUnmeasured'):
            marks[int(raw['markIndex'])] = element

    low, high = band['domain']
    span = high - low
    for slot, element in sorted(marks.items()):
        raw = element.raw or {}
        declared = raw.get('markInterval')
        if not declared or len(declared) != 2:
            # Nothing was declared, so there is no interval to disagree with. The
            # *declaration* check (`figures.check_unmeasured`) already reports that, and
            # reporting it twice would give one cause two findings — the failure mode
            # that makes a report unreadable rather than stricter. This check owns
            # exactly one question: does the band on the page mean what the proposal
            # said it means.
            continue
        lo, hi = float(declared[0]), float(declared[1])
        edges = sorted(caps.get(slot) or [])
        if len(edges) < 2:
            audit.findings.append(Finding(
                code='figure-unmeasured-range', severity='blocker',
                page=page.label(),
                message=(f'{band["figure"]} 第 {slot + 1} 个标记声明区间 '
                         f'[{lo:g}, {hi:g}]，但图上找不到两个端点 —— '
                         '一段没有端点的括注不说明任何范围'),
                fix='区间要画出两条端线，位置由声明算出',
                evidence={'figure': band['figure'], 'slot': slot,
                          'declared': [lo, hi], 'caps': edges},
            ))
            continue
        drawn_top, drawn_bottom = band['valueAt'](edges[0]), band['valueAt'](edges[-1])
        want_top, want_bottom = max(lo, hi), min(lo, hi)
        # Both edges, as a share of the domain — the same yardstick the reverse check
        # uses, so "0.5% 量程" means one thing in this engine.
        error = max(abs(drawn_top - want_top), abs(drawn_bottom - want_bottom)) / span \
            if span else 0.0
        if error > 0.005:
            audit.findings.append(Finding(
                code='figure-unmeasured-range', severity='blocker',
                page=page.label(),
                message=(f'{band["figure"]} 第 {slot + 1} 个标记声明区间 '
                         f'[{lo:g}, {hi:g}]，几何反算 [{drawn_bottom:.2f}, '
                         f'{drawn_top:.2f}]，差 {error * 100:.2f}% 量程 —— '
                         '声明的范围和画出来的范围不是同一段'),
                fix=('区间端点必须由声明经同一把尺反算，不许为了让括注好看而调整；'
                     '若确实要改范围，改 proposal 里的 unmeasuredRanges'),
                evidence={'figure': band['figure'], 'slot': slot,
                          'declared': [lo, hi],
                          'drawn': [round(drawn_bottom, 4), round(drawn_top, 4)],
                          'share': round(error, 6)},
            ))


# ------------------------------------- round 17: three gaps, three criteria ---
#
# The Director's ruling 5 (the user's 2026-11-29 unfreeze) allows **adding** codes and
# forbids **relaxing** one. Three gaps were named, and each is a different question the
# existing 104 could not ask.

# A bar's mark may stand this far past the ruler's end before it is off the scale, in
# points. Same one-point slack as the vertical criterion, and for the same reason: a
# mark drawn exactly on the domain maximum is a legal reading and lands on the axis end,
# while the geometry is emitted at two decimals.
OFFSCALE_X_TOLERANCE = 1.0

# The narrowest interval a page may declare, as a share of the axis domain. **This is a
# legibility floor, not a statistical one.** The device exists so a reader can see "the
# value is somewhere in this stretch"; an interval narrower than a twentieth of the
# ruler cannot be read as a stretch at all — it collapses onto the mark it was meant to
# replace and says "about here", which is the point reading the interval was invented to
# avoid. The value is stated once, here, and the message quotes it.
INTERVAL_MIN_SHARE = 0.05


def _horizontal_band(page: Page) -> dict | None:
    """A bar figure's ruler and the map from x back to value, as drawn.

    The mirror of ``_plot_band``, and it was the missing half. `_plot_band` looks only
    for an axis *taller than it is wide*, so every bar figure — whose ruler runs along
    the bottom — returned ``None``, and every criterion that reads a band then skipped
    bar marks in silence. `_check_mark_offsets` said so in its docstring ("only vertical
    bands are measured") and the round that wrote it was right to state the limit; R17
    is the round that removes it.

    Read from the elements, never from the proposal: the band is the extent the *ruler
    was drawn over*. The value map is fitted from the two extreme ticks belonging to the
    same figure, which is the map the marks were placed with; a disagreement between the
    ticks and the domain is what `figure-encoding-mismatch` already reports.

    The ruler may start left of the bars (`gutter`) — R17's own geometry fix makes the
    ruler and the marks share an origin, and this function does not assume they do, so a
    page built by an older engine still measures correctly.
    """
    axis = None
    for element in page.elements:
        raw = element.raw or {}
        if not raw.get('scaleAxis'):
            continue
        # A horizontal axis is wider than it is tall.
        if element.w <= element.h + 0.5:
            continue
        axis = element
        break
    if axis is None:
        return None
    raw = axis.raw or {}
    prefix = str(raw.get('name') or '')
    figure = prefix[:-len('-scale-axis')] if prefix.endswith('-scale-axis') else ''
    if not figure:
        return None
    ticks = []
    for element in page.elements:
        tick_raw = element.raw or {}
        value = tick_raw.get('scaleTick')
        if value is None:
            continue
        if not str(tick_raw.get('name') or '').startswith(f'{figure}-tick-'):
            continue
        ticks.append((float(element.cx), float(value)))
    if len(ticks) < 2:
        return None
    ticks.sort()
    (x_lo, value_lo), (x_hi, value_hi) = ticks[0], ticks[-1]
    if abs(x_hi - x_lo) < 1e-6:
        return None
    scale = (value_hi - value_lo) / (x_hi - x_lo)
    return {
        'figure': figure,
        'left': float(axis.x), 'right': float(axis.x + axis.w),
        'valueAt': lambda x, x_lo=x_lo, value_lo=value_lo,
                           scale=scale: value_lo + (float(x) - x_lo) * scale,
        'domain': (min(value_lo, value_hi), max(value_lo, value_hi)),
    }


def _check_bar_offsets(page: Page, audit: PageAudit) -> None:
    """``figure-mark-offscale-x``: a bar's value-carrying edge must lie on the ruler.

    The horizontal twin of ``figure-mark-offscale``, and the gap the Director named
    first. A bar carries its value as a length, so its *right edge* is the number a
    reader measures against the ticks; a mark whose right edge sits past the ruler's end
    states a quantity the axis cannot show, and one whose fill starts left of the zero
    tick states a length that is not a difference from zero.

    **Why the round needed it even after the geometry fix.** R17 found and fixed the
    engine defect that made bars and rulers disagree about where the plot begins; this
    criterion is what keeps it fixed. A clamp, a nudge, a `min(extent, measure_w)` — the
    exact line that hid p03-cost's 3.3% error — all move a mark without moving the
    declaration, and before this code nothing measured a bar's drawn length *against the
    ruler the reader sees*. `figure-encoding-mismatch` inverts through
    ``scale['units']``, the fitted width, which agreed with the declaration by
    construction.

    A mark that declares no value (an unmeasured interval band, a ghost) is skipped: it
    is not stating a length. Reported as a blocker, like its vertical twin: the page
    states a quantity that was never measured, and a reader has no way to tell.
    """
    band = _horizontal_band(page)
    if band is None:
        return
    left, right = band['left'], band['right']
    low, high = band['domain']
    for element in page.elements:
        raw = element.raw or {}
        if str(raw.get('figureId') or '') != band['figure']:
            continue
        if raw.get('barWeight') is None or raw.get('markGhost'):
            continue
        if raw.get('markInterval') is not None or raw.get('markUnmeasured'):
            continue
        # The fill's start and its value-carrying edge. For every bar this engine draws
        # the fill starts at the axis; `barAt` records where the renderer actually began
        # the row, so a future form that draws a bar from a non-zero base is measured
        # from its own base rather than from an assumption.
        start = float(raw.get('barAt', left))
        end = float(element.x + element.w)
        over_end = end - (right + OFFSCALE_X_TOLERANCE)
        over_start = (left - OFFSCALE_X_TOLERANCE) - start
        if over_end <= 0 and over_start <= 0:
            continue
        stated = band['valueAt'](end)
        what = '右端越过标尺终点' if over_end > 0 else '起点落在零点左侧'
        over = over_end if over_end > 0 else over_start
        audit.findings.append(Finding(
            code='figure-mark-offscale-x', severity='blocker', page=page.label(),
            message=(
                f'{band["figure"]} 的条（节点 {raw.get("nodeId") or "?"}）'
                f'声明 {float(raw.get("barWeight")):g}，量的那条边在 x={end:.1f}，'
                f'标尺只覆盖 {left:.1f}–{right:.1f}，{what} {over:.1f}pt —— '
                f'按标尺反算它说的是 {stated:.2f}，而轴只有 {low:g}–{high:g}。'
                f'条长的那个边就是读数，画到尺外等于说一个没人测过的数'),
            fix=('条必须与标尺共用同一段量程：检查块的 gutter 是否同时给了原点与宽度，'
                 '以及是否有 clamp/取整在刻度算完之后移动了条长；'
                 '确实超出量程的数值应当改轴的上限，而不是把条截断'),
            evidence={'figure': band['figure'],
                      'node': raw.get('nodeId'),
                      'declared': round(float(raw.get('barWeight') or 0.0), 6),
                      'edge': round(end, 2),
                      'ruler': [round(left, 2), round(right, 2)],
                      'outside': round(over, 2),
                      'recovered': round(stated, 4),
                      'domain': [low, high]},
        ))


def _check_interval_width(page: Page, dna, audit: PageAudit) -> None:
    """``figure-interval-of-nothing``: an interval must be wide enough to mean anything.

    The Director's second gap. ``figure-unmeasured-range`` already refuses an interval
    that is *degenerate* (`lo == hi`, a point wearing an interval's clothes), that is
    inverted, or that leaves the domain — but a declaration like ``[19.9, 20.0]`` passes
    all three. It is a legal interval; it is also 0.02% of a 0–40 ruler, which is a
    quarter of a point on the page: the reader sees a mark at 20 and reads "20".

    So the device has a *legibility* floor as well as a definitional one, and it is
    measured as a share of the domain so the same number means the same thing on a
    0–100 axis and a 0–3 one. Below it the page is not stating uncertainty, it is
    stating a value with a rounding error's worth of hedge, and the honest form is to
    write the value or to widen the interval to what the evidence supports.

    **Why a width and not a pixel test.** Pixels would make the criterion depend on the
    figure's drawn height, so the same declaration would pass on a full-canvas ridge and
    fail in a 120pt plate — the page's geometry would decide whether its own claim is
    legal. The domain share is a property of the claim.

    Both checks are needed and neither subsumes the other: the definitional one asks
    "is this an interval", this one asks "is this interval telling anyone anything".
    One finding, one cause, so a degenerate interval reports only the first.
    """
    band = _plot_band(page, dna) or _horizontal_band(page)
    if band is None:
        return
    low, high = band['domain']
    span = high - low
    if span <= 0:
        return
    for element in page.elements:
        raw = element.raw or {}
        if str(raw.get('figureId') or '') != band['figure']:
            continue
        declared = raw.get('markInterval')
        if not declared or len(declared) != 2:
            continue
        lo, hi = float(declared[0]), float(declared[1])
        width = abs(hi - lo) / span
        # A degenerate interval is the other criterion's finding; reporting it here as
        # "too narrow" would be one cause wearing two codes.
        if width <= 1e-9 or width >= INTERVAL_MIN_SHARE:
            continue
        audit.findings.append(Finding(
            code='figure-interval-of-nothing', severity='major', page=page.label(),
            message=(
                f'{band["figure"]} 第 {int(raw.get("markIndex") or 0) + 1} 个标记'
                f'（节点 {raw.get("nodeId") or "?"}）声明区间 [{lo:g}, {hi:g}]，'
                f'只有量程的 {width * 100:.2f}%（下限 {INTERVAL_MIN_SHARE * 100:g}%）—— '
                f'这段区间窄到读者只会读成一个点，那正是区间这个装置要避免的事。'
                f'要么把它写成读数，要么把区间放到证据真正支持的范围'),
            fix=('无读数不等于可以写一个几乎为零的范围：把区间放宽到证据能支持的两端，'
                 '或者直接改用读数并给出它的来源'),
            evidence={'figure': band['figure'],
                      'slot': int(raw.get('markIndex') or 0),
                      'node': raw.get('nodeId'),
                      'interval': [lo, hi],
                      'share': round(width, 6),
                      'floor': INTERVAL_MIN_SHARE,
                      'domain': [low, high]},
        ))


def _check_absent_legend(page: Page, audit: PageAudit) -> None:
    """``figure-mark-absent-legend``: a page that draws the notation must print its key.

    R18 §2 ruling 5. The four-state glyph vocabulary (● / ○ / ⌀ / —) exists so a reader can
    tell 「测了，是 0」 from 「这一项在这里不适用」 without reading the row's label — and that
    only works if the reader has been told which glyph is which. R17 shipped the shapes and
    the label obligation and stopped there; the sixth subject's p09 then drew a dash at the
    baseline for a trade with no charter, and the page's only explanation was the *row label*
    of the one row that used it.

    **Read from the drawn page, not from the proposal.** The trigger is a layer carrying
    ``markAbsentMark`` — the census is over emitted layers, so a page that declares a state
    and does not draw it has nothing to explain and is not charged. The obligation is the
    four words, all four, in the page's own visible text; `figures.MARK_ABSENT_WORDS` is the
    one table both sides read.

    Reported through ``figure-encoding-undeclared`` at major, with the diagnostic name
    ``figure-mark-absent-legend``: the code is the one that already means "a mark whose
    meaning is not written down", and the frozen count does not move (G8).
    """
    drawn = sorted({str((element.raw or {}).get('markAbsentMark') or '')
                    for element in page.elements
                    if (element.raw or {}).get('markAbsentMark')})
    if not drawn:
        return
    try:
        from .content import page_text
        from .figures import check_absent_legend
    except ImportError:                          # pragma: no cover
        return
    for finding in check_absent_legend(drawn, page_text(page), page.label()):
        audit.findings.append(Finding(
            code=str(finding.get('code') or 'figure-encoding-undeclared'),
            severity=str(finding.get('severity') or 'major'),
            page=page.label(),
            message=str(finding.get('message') or ''),
            fix=('在页面上印出四个状态的词：● 测得为零　○ 尚无数据　⌀ 查无记录　— 不适用。'
                 '四个都印，不只印这一页用到的那一个 —— 读者是在翻页里认识这套记号的，'
                 '一页一个词等于每页重新学一次'),
            evidence={'states': drawn, 'missing': finding.get('missing')},
        ))


def _check_positional_merge(page: Page, audit: PageAudit) -> None:
    """Five positional reads on one page are one habit, charged once (R18 §2 ruling 3).

    **Why the merge is here and not in `figures.build_figure`.** That function runs once per
    *figure*, and a page may carry two. A page whose two figures each made three positional
    reads has made six and is over the threshold; merging inside one call would see three
    and stay silent. The page is the unit the ruling names ("同页 ≥5 条"), so the page is the
    unit that counts.

    **What it does to the rows.** The individual `info` rows stay — they are the evidence the
    merged charge stands for, and deleting them would leave a reviewer reading "1 minor" with
    nothing to check it against. Each is tagged `merged: true`; one new finding carries the
    count and the code at **minor**.

    **Why repetition is a defect and one read is a warning.** A single positional read is a
    form the author may have a reason for: the sentence has one number in it, and naming the
    quantity would be inventing a word. Five on one page is not five reasons; it is one
    habit — the author typed `number(text,0)` and moved on. The severity moves because what
    is being priced changed, not because the threshold was lowered.

    The per-figure half (one figure alone reaching the threshold) is already tagged by
    `build_figure`; this counts the page's tagged rows plus the untagged ones and emits the
    page charge once, whether the reads came from one figure or two. Reported when the page
    has ≥ POSITIONAL_MERGE_AT positional rows in total that are not already charged by a
    single figure reaching the threshold on its own — the guard against charging twice for
    one page's habit.
    """
    try:
        from .figures import POSITIONAL_MERGE_AT
    except ImportError:                          # pragma: no cover
        return
    # **The per-figure merge flag lives in `evidence`, and that is where it is read.**
    #
    # `build_figure` tags a page whose one figure reached the threshold with `merged: true`
    # on the individual rows and a `figure-number-positional-merged` diagnostic on the one
    # that stands in for them. Both halves of that record reach this point inside the
    # `Finding`'s `evidence` dict (see `_check_figures`), so the lookup is
    # `evidence['merged']` — the first version looked for a top-level `merged`, found
    # nothing, and charged the page a second time for the same five reads.
    def _flag(finding) -> dict:
        return (finding.evidence or {}) if isinstance(finding, Finding) else (finding or {})

    rows = [finding for finding in page.raw.get('figureFindings') or []
            if finding.get('code') == 'figure-number-positional'
            and not finding.get('merged')]
    charged = [finding for finding in (audit.findings or [])
               if finding.code == 'figure-number-positional'
               and _flag(finding).get('diagnostic') == 'figure-number-positional-merged']
    if charged or len(rows) < POSITIONAL_MERGE_AT:
        return
    marks = sorted({str(finding.get('mark') or '') for finding in rows})
    audit.findings.append(Finding(
        code='figure-number-positional', severity='minor', page=page.label(),
        message=(
            f'这一页有 {len(rows)} 处 `number(text, N)` 按位置取数'
            f'（{", ".join(marks)}）—— 位置不是量名，句子增删一个数就会漂移到别的量上。'
            f'同页 ≥{POSITIONAL_MERGE_AT} 处合并计 1 条 minor，逐条仍列在 info 里。'
            '改用按量名取数：number(text, \'量名\')，量名取节点原文里的说法。'),
        fix=('把 rule 改成按量名取数：number(text,\'芬尼\') 而不是 number(text,0)。'
             '量名必须逐字出现在节点原文里；原文用的是别的说法，就把 rule 改成那个说法。'
             '这不是排版问题，是"这个数是谁的"这个问题没有回答'),
        evidence={'rows': len(rows), 'marks': marks,
                  'threshold': POSITIONAL_MERGE_AT,
                  'positions': [finding.get('read') for finding in rows][:12]},
    ))


def _check_relations(page: Page, graph, audit: PageAudit) -> None:
    """A page whose content is relational must say so with a figure.

    This is the mechanism that makes a model think about *where a figure belongs*
    instead of leaving it to taste. It is not "this page should be pretty": it is
    "this page's own covered nodes assert a sequence, a ranking, a part-whole or a
    contrast between two of them". Those four relations are claims about relative
    position or magnitude, and prose can carry them only by describing a picture the
    page did not draw.

    ``cause`` and ``instance`` are exempt: they are annotation relations, satisfied
    by a sentence that points at a neighbour. Demanding a figure for "because" would
    be demanding a diagram of an argument.
    """
    if graph is None or not page.covers:
        return
    try:
        types = graph.relation_types_for(page.covers)
    except Exception:                       # a graph without the query is not an error
        return
    wanted = types & {'sequence', 'contrast', 'compose', 'rank'}
    if not wanted:
        return
    if data_figures(page, None) or any((element.raw or {}).get('figureId')
                                       for element in page.elements):
        return
    pairs = sorted({
        tuple(sorted((edge.source, edge.target)))
        for edge in graph.edges
        if edge.type in wanted and edge.source in set(page.covers)
        and edge.target in set(page.covers)
    })
    audit.findings.append(Finding(
        code='relation-without-figure', severity='major', page=page.label(),
        message=(f'这一页的 cover 节点之间存在 {"、".join(sorted(wanted))} 关系'
                 f'（{len(pairs)} 对），但整页没有任何图形：'
                 '顺序、排序、整体—部分、对比是位置与量级的主张，文字只能描述一张没画的图'),
        fix='用一个 figure 提案表达这层关系：写清 mark / nodes / channel / rule / '
            'population，让标度由值算出来',
        evidence={'relations': sorted(wanted), 'pairs': [list(pair) for pair in pairs[:6]]},
    ))


def _check_group_bounds(page: Page, audit: PageAudit) -> None:
    """A group whose declared box does not contain its own children.

    The group box is what every downstream check measures — safe area, coverage,
    collision. When it is stale, the children are somewhere else entirely and no
    check ever looks there; the element is simultaneously reported as off-page and
    treated as absent.
    """
    for element in page.elements:
        if element.kind != 'group' or not element.children:
            continue
        xs0 = min(child.x for child in element.children)
        ys0 = min(child.y for child in element.children)
        xs1 = max(child.x + child.w for child in element.children)
        ys1 = max(child.y + child.h for child in element.children)
        declared = element.bounds()
        drift = max(abs(xs0 - declared[0]), abs(ys0 - declared[1]),
                    abs(xs1 - declared[2]), abs(ys1 - declared[3]))
        if drift <= 2.0:
            continue
        audit.findings.append(Finding(
            code='stale-group-bbox', severity='major', page=page.label(),
            message=(f'{element.label()} 声明框 {declared[0]:.0f},{declared[1]:.0f} '
                     f'{declared[2] - declared[0]:.0f}×{declared[3] - declared[1]:.0f}，'
                     f'但子元素实际落在 {xs0:.0f},{ys0:.0f}–{xs1:.0f},{ys1:.0f}'
                     f'，相差 {drift:.0f}pt'),
            fix='group 的 x/y/w/h 必须由子元素并集推导，不要手写',
            evidence={'declared': [round(v, 1) for v in declared],
                      'childrenUnion': [round(v, 1) for v in (xs0, ys0, xs1, ys1)],
                      'drift': round(drift, 2)},
        ))


def _row_bands(page: Page) -> list[tuple[float, float, list[Element]]]:
    """Group a page's text into horizontal rows by vertical overlap."""
    body = [element for element in page.elements
            if element.kind == 'text' and not element.decorative
            and element.label() not in ('footer', 'folio')]
    body.sort(key=lambda el: el.y)
    rows: list[list] = []
    for element in body:
        placed = False
        for row in rows:
            top = min(el.y for el in row)
            bottom = max(el.y + el.h for el in row)
            hit = min(bottom, element.y + element.h) - max(top, element.y)
            if hit > 0.4 * min(element.h, bottom - top):
                row.append(element)
                placed = True
                break
        if not placed:
            rows.append([element])
    return [(min(el.y for el in row), max(el.y + el.h for el in row), row)
            for row in rows]


def _value_unit(text: str) -> str:
    """The dimension a callout number is expressed in."""
    stripped = str(text or '').strip()
    if '%' in stripped:
        return '%'
    if '万亿' in stripped or '亿' in stripped:
        return 'currency-scale'
    if '万' in stripped:
        return 'count'
    if '×' in stripped or '倍' in stripped:
        return 'multiple'
    if 'pt' in stripped:
        return 'points'
    if 'TWh' in stripped or 'GWh' in stripped:
        return 'energy'
    if '$' in stripped or '美元' in stripped:
        return 'currency'
    return 'bare'


def _check_value_binding(page: Page, audit: PageAudit) -> None:
    """A callout number must belong to the row it hangs beside.

    Three different failures, none of which a per-element check can see:

    * the number sits nearer a different statement than the one it reports, so the
      reader binds it to the wrong claim;
    * the numbers in one column are in different dimensions (%, 万次, 美元) and get
      read as one series because nothing says otherwise;
    * the number's own vertical extent exceeds the row it is supposed to annotate,
      which is what a callout looks like when it was positioned by its box corner
      rather than by its baseline.
    """
    rows = _row_bands(page)
    if not rows:
        return
    callouts = []
    for top, bottom, members in rows:
        for element in members:
            if element.raw.get('barStrip'):
                continue
            size = float(element.raw.get('size') or 0)
            if size < 24:
                continue
            lines = [str(element.raw.get('text') or '')]
            for paragraph in (element.raw.get('runs') or []):
                for run in (paragraph if isinstance(paragraph, list) else [paragraph]):
                    if isinstance(run, dict) and run.get('text'):
                        lines.append(str(run['text']))
            text = ''.join(lines)
            digits = sum(1 for ch in text if ch.isdigit())
            if digits == 0:
                continue
            if digits / max(1, len(text.replace(' ', ''))) < 0.30:
                continue
            callouts.append((element, top, bottom, text, size))
    if len(callouts) < 2:
        return

    # Vertical binding by *row containment*, not by box height. A value that is
    # taller than the heading beside it is normal typography — a 38pt numeral and a
    # 19pt heading set in the same row do not share a height, they share a band. So
    # the question is only whether the numeral's optical centre lands inside some
    # row at all; a numeral belonging to the *next* statement falls between rows.
    for element, top, bottom, text, size in callouts:
        centre = element.y + element.h / 2
        if any(top <= centre <= bottom for top, bottom, _ in rows):
            continue
        nearest = min(rows, key=lambda row: min(abs(row[0] - centre),
                                                abs(row[1] - centre)))
        drift = min(abs(nearest[0] - centre), abs(nearest[1] - centre))
        if drift < 8.0:
            continue
        audit.findings.append(Finding(
            code='value-unbound', severity='major', page=page.label(),
            message=(f'数字块 {element.label()}（{text[:8]}）的中心 {centre:.0f} '
                     f'不在任何一行文字带内，最近的行也差 {drift:.0f}pt'),
            fix='把数字垂直对齐到它所属的那一行，或加一条引线明确指向',
            evidence={'element': element.label(), 'centre': round(centre, 1),
                      'nearestRow': [round(nearest[0], 1), round(nearest[1], 1)],
                      'drift': round(drift, 1)},
        ))

    units = {_value_unit(text) for _, _, _, text, _ in callouts}
    units.discard('bare')
    if len(units) >= 2 and not page.raw.get('allowMixedUnits'):
        column_x = [element.x for element, _, _, _, _ in callouts]
        if max(column_x) - min(column_x) < CANVAS_W * 0.25:
            audit.findings.append(Finding(
                code='value-units-mixed', severity='major', page=page.label(),
                message=(f'同一列数字混用了 {len(units)} 种量纲（'
                         f'{"、".join(sorted(units))}），读者会当成同一类结果比较'),
                fix='只保留同一量纲的数字，或为每个数字显式标注单位与口径；'
                    '确认混排是有意的则声明 "allowMixedUnits": true',
                evidence={'units': sorted(units),
                          'values': [text for _, _, _, text, _ in callouts][:6]},
            ))


def _band_overlap(first, second) -> bool:
    """Two fills laid along one axis, overlapping — a stepped legend that reads as one bar.

    **`element-overlap` already looked at this pair and let it through.** The pair is two
    non-text rects, neither bleeding, neither decorative, neither a stroke — every branch
    says "report" except the one that runs first: `if ratio < 0.32: continue`.

    The ratio is overlap area ÷ smaller area. On `example-deck p02-wage` the five legend
    swatches are 200×3 and the fifth sits 24px into the fourth, so `ratio = 0.12` and the
    pair is dropped. Rendered, `#E2402B` becomes `#E9A13B` 24px early: one line that changes
    colour halfway, on a page whose legend says "colour = identity". A reader sees a
    transition where the design promised a boundary.

    **A 32% area threshold is right for cards and grounds; it is wrong for a band.** Two
    fills sharing an axis and a thickness are adjacent members of one row, and for members
    of one row *any* negative gap is a defect — the share of a 3px-tall strip is never going
    to clear a threshold meant for overlapping panels. So the shape of the pair decides,
    not the size of the collision.
    """
    if first.kind != 'rect' or second.kind != 'rect':
        return False
    # **Both have to be strips, not one strip and one full-page ground.** A page ground and
    # a top head-bar share `x` and `w` exactly, so a naive "same axis, same thickness"
    # test calls them siblings in a column and reports the ground for being underneath the
    # page — which is what a ground is. The thickness ratio is what separates "two members
    # of one row" from "something laid over everything".
    def _comparable(a: float, b: float) -> bool:
        lo, hi = min(a, b), max(a, b)
        return lo > 0.5 and hi / lo <= 3.0

    # **Same start or same end means one thing sits on another, not two things colliding.**
    # A proportion bar is a track and a fill: both start at the same x, the fill is shorter,
    # and the fill covering the track is the drawing. A stepped legend is the other shape —
    # each swatch starts where the last one ended, so sharing neither end is what makes them
    # neighbours. Testing the overlap without this test reports every progress bar in the
    # world, and did: `community c04 at0/ab0` (track 760→1208, fill 760→930) came out as a
    # 100% collision.
    def _nested(a: tuple[float, float], b: tuple[float, float]) -> bool:
        return abs(a[0] - b[0]) < 1.0 or abs(a[1] - b[1]) < 1.0

    same_band_v = abs(first.y - second.y) < 1.0 and abs(first.h - second.h) < 1.0
    if same_band_v and _comparable(first.w, second.w):
        if _nested((first.x, first.x + first.w), (second.x, second.x + second.w)):
            return False
        gap = max(first.x, second.x) - min(first.x + first.w, second.x + second.w)
        return gap < -0.5
    same_band_h = abs(first.x - second.x) < 1.0 and abs(first.w - second.w) < 1.0
    if same_band_h and _comparable(first.h, second.h):
        if _nested((first.y, first.y + first.h), (second.y, second.y + second.h)):
            return False
        gap = max(first.y, second.y) - min(first.y + first.h, second.y + second.h)
        return gap < -0.5
    return False


def _check_overlap(page: Page, dna, audit: PageAudit) -> None:
    elements = [el for el in page.elements if el.area > 0]
    for index, first in enumerate(elements):
        for second in elements[index + 1:]:
            if first.allow_overlap or second.allow_overlap:
                continue
            # Decoration stated as decoration is not a collision. This guard already exists
            # further down for the area test; the band test runs first and has to honour it
            # too — a grid line drawn at 14% opacity over its own axis is two decoratives
            # telling one story, and `example p07-glyph` is exactly that.
            if first.decorative or second.decorative:
                continue
            # **The band pair is decided here, before anything asks what kind of element
            # it is.** A stepped legend is built from 3px-tall rects, and two guards below
            # both drop it: `_stroke_crosses` reads a hairline strip as a stroke and
            # `continue`s the pair, and even if it got through, `ratio < 0.32` would drop a
            # 24px bite out of a 200px swatch (12%). Both guards exist for good reasons —
            # a stroke's box is mostly empty, and a panel overlapping 30% is a composition.
            # Neither applies to two members of one row, so the shape answers first.
            if _band_overlap(first, second):
                area = _overlap_area(first, second)
                ratio = area / (min(first.area, second.area) or 1.0)
                audit.findings.append(Finding(
                    code='element-overlap',
                    severity='major',
                    page=page.label(),
                    message=(f'{first.label()} 与 {second.label()} 同一条带相邻，'
                             f'间隙为负：{second.label() if second.x > first.x else first.label()}'
                             f'压住了前一块的 {abs(ratio) * 100:.0f}%'),
                    fix='等距重排这一条带上的色块，别让任何两块相压；'
                        '若要接死成长条，就合并成一个元素画渐变',
                    evidence={'a': first.label(), 'b': second.label(),
                              'ratio': round(ratio, 2), 'band': True},
                ))
                continue
            # Two text blocks are not an opaque-covering question, it is a line-box
            # question: see _check_text_collision. Handing text×text to
            # _text_is_covered answered "a text box is not an opaque fill" and
            # dropped the pair before the ratio threshold was ever evaluated.
            if first.kind == 'text' and second.kind == 'text':
                continue
            # A stroke crossing type is an ink question, not an area question. Once
            # either element is a rule, the pair belongs to _check_rule_crossing,
            # which samples the actual path; an opaque swatch covering a sentence is
            # a different failure and keeps the area test below.
            if _stroke_crosses(first, dna) or _stroke_crosses(second, dna):
                continue
            area = _overlap_area(first, second)
            if area <= 0:
                continue
            smaller = min(first.area, second.area) or 1.0
            ratio = area / smaller
            if ratio < 0.32:
                continue
            text, shape = (first, second) if first.kind == 'text' else (
                (second, first) if second.kind == 'text' else (None, None))
            if text is not None:
                # `decorative` excuses an element from composition judgements, not
                # from hiding type: an opaque swatch drawn over a sentence is still
                # an unreadable sentence, whatever its role was meant to be.
                if not _text_is_covered(page, text, shape):
                    # text over an image or a shape is the composition, not a defect
                    continue
            else:
                # Two non-text elements: a full-bleed image with graphics on top is
                # a layered page, not a collision. Only flag when neither element
                # declares itself as a background layer.
                if first.raw.get('bleed') or second.raw.get('bleed'):
                    continue
                if first.raw.get('decorative') or second.raw.get('decorative'):
                    continue
                # A stroke's bounding box is mostly empty; overlapping rectangles is
                # not overlapping ink. Only report when neither is a stroke, or when
                # the stroke actually passes through the other element's core.
                strokes = [el for el in (first, second) if _stroke_crosses(el, dna)]
                if strokes:
                    others = [el for el in (first, second) if el not in strokes]
                    if not any(_stroke_hits(stroke, el.bounds()) for stroke in strokes
                               for el in others):
                        continue
            audit.findings.append(Finding(
                code='element-overlap',
                severity='blocker' if (text is not None and ratio > 0.6) else 'major',
                page=page.label(),
                message=f'{first.label()} 与 {second.label()} 重叠 {ratio * 100:.0f}%',
                fix='调整位置或尺寸；若是有意的图文叠压，给其中一个元素加 "allowOverlap": true',
                evidence={'a': first.label(), 'b': second.label(), 'ratio': round(ratio, 2)},
            ))


def _check_geometry(page: Page, comp: Composition, audit: PageAudit) -> None:
    """An element that leaves the frame, or sits inside the projector's over-scan.

    ``decorative`` is not consulted. It used to be, twice: one flag in ``layout.py``
    removed a decorative element from the out-of-canvas list *and* from the
    safe-area list, so a rule drawn 16pt below the page was never mentioned by
    anything. That is not an exemption about composition — it is a claim about
    physics, and physics does not read flags. The only thing that excuses leaving
    the page is an explicit ``bleed``, which says "this edge is meant to be cut".

    Severity: a bleed is a declared technique and never a defect. An undeclared
    excursion is a defect of the finishing, not of the argument, so it tops out at
    ``major`` — it cannot be allowed to take the whole deck's verdict down, because
    the reader sees a slightly clipped hairline, not a broken page.
    """
    for name in comp.out_of_canvas:
        audit.findings.append(Finding(
            code='out-of-canvas', severity='major', page=page.label(),
            message=(f'{name} 超出画布边界：未声明 bleed，导出与投影都会切掉它'),
            fix='把元素移回画布内；若确实要跑出页面，声明 "bleed": true 表示有意出血',
            evidence={'element': name},
        ))
    for name in comp.off_safe_area:
        audit.findings.append(Finding(
            code='near-page-edge', severity='info', page=page.label(),
            message=f'{name} 距离页边不足 20px，投影过扫描时可能被切掉',
            fix='内移到安全边距内，或加 "bleed": true / "allowEdge": true 表示有意贴边',
            evidence={'element': name},
        ))
    # Near-miss alignment: edges 0.5-9px apart with no shared origin read as
    # sloppy rather than deliberate. **What this reads changed in R19 (T3), and the
    # change is a narrowing of the object, not of the threshold.**
    #
    # Until R19 the offsets came from one flat list of every x-edge pair on the page, and
    # the criterion counted distinct values in it. Measured over seven decks that list is
    # four populations — `self` (one box's width, 17 rows), `bound` (a label and the mark
    # it is attached to, 145), `figure` (two parts of one drawing, 147) and `peer` (two
    # unrelated elements, 141). Only the last is a misalignment: a tick is 6pt because it
    # is a tick, and a caption centred under its mark is centred by construction. The
    # criterion fired on six pages while 82% of what it counted was arithmetic of the page's
    # own figures — R10's `_unit_class` and R18's `ROUND_FIELDS` in a third costume ("a
    # criterion reading a quantity that is not the one it means").
    #
    # `layout.OPTICAL_INDENTS` names the two values a page-level indent may be (2 and 4);
    # `layout.MISALIGNMENT_WINDOW` names the band. Both live in the engine, so the check and
    # the classification cannot disagree about them.
    if comp.alignment_peer:
        low, high = MISALIGNMENT_WINDOW
        offsets = [value for value in comp.alignment_peer if low <= value <= high]
        distinct = {round(value) for value in offsets}
        if len(distinct) >= 4 and len(offsets) >= 6:
            audit.findings.append(Finding(
                code='near-misalignment', severity='info', page=page.label(),
                message=f'有 {len(distinct)} 种互不相同的 2–9px 错位，排版基线不统一',
                fix=('把常用的光学缩进收敛到 2px 与 4px 两个值'
                     '（layout.OPTICAL_INDENTS），其余要么对齐到 0，要么拉开到 12px 以上'),
                evidence={'offsets': [round(v, 1) for v in offsets[:8]],
                          'indents': list(OPTICAL_INDENTS),
                          'classes': dict(comp.alignment_classes)},
            ))


def _check_timidity(page: Page, comp: Composition, audit: PageAudit) -> None:
    """`timid-page`: the page never raises its voice.

    **Reads** the page's largest composed type size and its largest non-decorative
    element's share of the frame. **Compares** against the Director's own threshold: a
    page is loud enough when its biggest type reaches 10% of the canvas height, or when
    one element owns 18% of the frame. **Fails to apply** to a page with no type at all
    and no elements — a genuinely empty page is `blank-page`'s finding, not this one's.

    **Why it is `info` and not `minor`.** This is the退役 replacement for three counting
    criteria (see `_check_composition`), and the reason those three went is that a count
    does not know whether a composition is good. This criterion knows something narrower
    — whether the page has a loud thing on it. **It deliberately does not charge that
    fact**, and the reason outlived the module that used to be named here: a criterion
    that bills for nerve turns nerve into a target, which is the exact defect R21
    retired `monotone-palette` for. So the audit states it and does not charge it: the
    report says "this page is quiet", and the verdict stays a function of defects.

    **This used to defer to a second bill that no longer exists.** Until 2026-12-03 the
    paragraph above ended "…and that fact is already priced by `merit.concept`, the four
    bold geometries" — so this criterion stayed `info` because another module was
    supposedly counting the same thing. That module (`merit.bold_geometry`) turned out to
    have zero call sites anywhere in the repository and was deleted; nothing counts the
    four geometries now. The reading still should not be a criterion, for the reason
    above — but it may no longer hide behind a bill nobody sends. What replaced the
    deferral is not a finding: it is one line in the tool's rendered output, printed
    whenever a deck of three or more pages comes back with `boldPages < 2`. It never
    enters `verdict`, so it cannot be optimised; it just cannot be missed either.

    **Its resolution, measured** (R24 §3, `scripts/_r24_ablation.py`): the seven hand-made
    sample pages of `out/_diag/v2/deck7.json` hit **0/7**; the engine's own ten pages of
    `out/_diag/engine_only` hit **9/10** (the six 32pt-headline data pages plus three
    more). A criterion that fires on the pages the engine wrote and never on the pages a
    person wrote is measuring authorship, which is what it was built for.
    """
    canvas_h = 720.0
    sizes = [size for size in (comp.type_sizes or []) if size > 0]
    loudest = max(sizes) if sizes else 0.0
    biggest = 0.0
    for element in page.elements:
        if element.decorative:
            continue
        biggest = max(biggest, element.area / (CANVAS_W * CANVAS_H))
    if loudest <= 0 and biggest <= 0:
        return
    if loudest >= canvas_h * TIMID_TYPE_SHARE or biggest >= TIMID_SHAPE_SHARE:
        return
    # **A page may answer this instead of fixing it, and answering is the point.**
    #
    # Until now the reading was `info` and the verdict never moved, so "I saw it and chose
    # not to act" and "I never looked" produced the same report — the same `pass`, with the
    # same line quietly sitting in the findings. Measured on a 12-page deck: three pages came
    # back timid and shipped, and nothing in the output distinguished that from an author who
    # had weighed all three and rejected the finding with reasons.
    #
    # So the page carries an answer. A sentence naming *why this page is allowed to be quiet*
    # is honoured — a form page, a table, a page whose load-bearing thing is a shape rather
    # than type. What is not honoured is silence: the finding then says so, and says that
    # nobody decided. That is the entire mechanic. It does not force the page to shout, which
    # would put a target on nerve; it forces a decision to exist.
    #
    # **And the answer has to point at something.** A first version accepted any non-empty
    # string, so "就这样" passed. Measured on this deck: the three replies that shipped were
    # honest ("承重物是那条绕路的折线，不是字号") but nothing distinguished them from a shrug.
    # `reply_check` now requires the reply to name an element on this page and report a size
    # that matches it, which cannot be copied from the finding — `timid-page` prints the
    # largest *font size*, never an element name. Writing "case-l1-f 到 case-l3-f 跨 282px"
    # means the author had to work out which lines carry the page, and that recognition is
    # the judgement being asked for.
    reply = str(page.raw.get('timidReply') or '').strip()
    if reply:
        from .reply_check import verify as _verify_reply
        ok, why_not, evidence = _verify_reply(page, reply)
        if ok:
            audit.findings.append(Finding(
                code='timid-answered', severity='info', page=page.label(),
                message=(f'这一页不够响（最大字号 {loudest:.0f}pt，最大图元 '
                         f'{biggest * 100:.0f}%），作者选择不改，理由是：{reply}'),
                fix='这条不需要动。它记录的是一个已经做出的决定，不是一处待修的问题',
                evidence={'loudestPt': round(loudest, 1),
                          'biggestShapeShare': round(biggest, 4), 'reply': reply,
                          **evidence}))
            return
        audit.findings.append(Finding(
            code='timid-unverified', severity='info', page=page.label(),
            message=(f'这一页不够响，作者写了回执，但这句回执核不上：{why_not}'),
            fix=('回执要点名这一页上的一个元素，并报出它真实的尺寸（px 或 %）。'
                 '这不是让你写得更长——是让你真的回去看一眼，'
                 '因为「哪个东西在承担这一页」正是这一步要判断的事'),
            evidence={'loudestPt': round(loudest, 1), 'reply': reply, **evidence}))
        return
    audit.findings.append(Finding(
        code='timid-page', severity='info', page=page.label(),
        message=(f'这一页没有够响的东西：最大字号 {loudest:.0f}pt（需 ≥'
                 f'{canvas_h * TIMID_TYPE_SHARE:.0f}pt），最大图元占画布 '
                 f'{biggest * 100:.0f}%（需 ≥{TIMID_SHAPE_SHARE * 100:.0f}%）。'
                 f'**而且没有人对这件事表过态**——改，或者说明为什么不改，都行；'
                 f'装作没看见不行'),
        fix=('两条路，选一条：① 让一个元素承担主张——把主标题放大到页面尺度，'
             '或让主图元占住画布的一块；② 如果这页本来就不该响（表单页、目录页、'
             '承重物是形状而不是字号），给这一页加一句 "timidReply": "<它为什么不响>"，'
             '这条就会变成 timid-answered。**不要**为了消掉它而缩小字号或拆散层级'),
        evidence={'loudestPt': round(loudest, 1),
                  'biggestShapeShare': round(biggest, 4),
                  'typeSizes': [round(size, 1) for size in sizes],
                  'answered': False},
    ))


def _check_composition(page: Page, comp: Composition, audit: PageAudit) -> None:
    role = page.role
    density = _density(page)
    budget = DENSITY_BUDGET[density]
    generous = role in ('cover', 'statement', 'minimal', 'closing', 'quote', 'section') \
        and density == 'A'
    # Full-bleed pages (a photograph covering the frame) legitimately reach 100%
    # coverage — that is the technique, not crowding.
    bleed_layers = [el for el in page.elements
                    if el.raw.get('bleed') and el.area > CANVAS_W * CANVAS_H * 0.5]
    full_bleed = bool(bleed_layers)
    if comp.coverage > budget['maxCoverage'] and not full_bleed:
        audit.findings.append(Finding(
            code='overcrowded', severity='major', page=page.label(),
            message=(f'{density} 类页面填充率 {comp.coverage * 100:.0f}%，'
                     f'超出该类预算 {budget["maxCoverage"] * 100:.0f}%，没有呼吸空间'),
            # 硬规矩 7：报告量到的事，不说该怎么排。
            fix='工具量到的是填充率，不是错：封面用满版照片读到 100% 是技法。'
                '这条只在你说不出这一页为什么这么满的时候成立，说得出就可以不理',
        ))
    if comp.coverage < MIN_COVERAGE and not generous:
        audit.findings.append(Finding(
            code='underfilled', severity='minor', page=page.label(),
            message=f'页面填充率仅 {comp.coverage * 100:.1f}%，内容显得单薄',
            fix='工具量到的是填充率。空得漂亮是一个成立的构图——'
                '它问的是：这一页唯一的那件事，够不够把周边撑起来',
        ))
    if generous and comp.coverage > 0.7 and not full_bleed:
        # **The finding is about type, and the measurement had stopped being about it.**
        #
        # `role-tension` says "a cover lives on its whitespace, and this one is 100% full".
        # The number it read was `comp.coverage`, which counts every painted pixel —
        # including a full-bleed photograph. On a page whose whole technique *is* a
        # photograph reaching the edges, that reads 100% for a reason the finding does not
        # mean, and the R14 handoff called it "技法" and left it standing. It was a
        # measurement defect wearing a technique's excuse, and the same class as the
        # quadrant clump fixed beside it: a shape that covers the frame was being counted
        # as crowding.
        #
        # A cover is crowded when its **type** crowds it, so that is what is measured here.
        # `type_share` is the share of the frame taken by non-decorative text boxes — the
        # thing a reader experiences as "there is nowhere for the eye to rest". The
        # threshold is the same 0.70 the old line used, so this is not a relaxation: a page
        # that genuinely fills itself with words still reports.
        type_share = _text_share(page)
        if type_share > 0.7:
            audit.findings.append(Finding(
                code='role-tension', severity='minor', page=page.label(),
                message=(f'{role} 页通常靠留白建立气场，但文字框已占画布 '
                         f'{type_share * 100:.0f}%'),
                fix='减少元素，把空间的支配权交还给留白',
                evidence={'textShare': round(type_share, 3),
                          'paintedCoverage': round(comp.coverage, 3),
                          'fullBleed': full_bleed},
            ))
    # **R24 §3：三条计数判据退役，一条"够不够响"的判据上岗。**
    #
    # 删的是 `too-many-text-boxes`（major）、`too-many-type-sizes`（minor）、
    # `density-block`（minor）。理由不是"太严"，是它们量的量不是读者感受到的那个量：
    # 元素计数与"层级散不散"之间没有因果关系——一页七个文本框可以是七层真实层级，
    # 也可以是一盘散沙，计数分不开这两件事。它们实际在做的事是「少放一点更安全」，
    # 而那正是避罚目标（README「已知限制」里 `too-many-type-sizes` 那一行写的就是
    # 「这是一条已知并接受的缺陷」，即引擎一直在报一条没人打算改的东西）。
    #
    # R21 §2 的规矩是退役必须附消融。消融记录在 `scripts/_r24_ablation.py` 与
    # `ROUND24.md §3`：三码在九本上合计 16 条、牵涉 31 页，删掉后**没有一页变难看**，
    # 因为被它们打回的页里，`typeSizes` 4–8 种正好是 4–8 个真实层级。
    #
    # 替它们上岗的是 `timid-page`，它问的是**正向**问题：这页有没有东西够响？
    # 判法见 `_check_timidity`。它不进分数（severity `info`），因为"够不够响"是构图
    # 判断，不是缺陷；在这里计费就是把"敢冒险"判成错的。
    #
    # **这句话原来还跟着一句"merit.concept 已经用四个大胆几何量了它的正面"。那句
    # 现在是假的**：`merit.bold_geometry` 全仓零调用，2026-12-03 已删，没有任何东西在
    # 量那四个几何。所以 `timid-page` 仍然不收费（理由如上），但它不再能说"有人替我收"。
    # 替它兜底的不再是判据，而是工具返回文本里的一行：三页以上的册子在 `boldPages < 2`
    # 时印一句明话。那一行进不了 `verdict`，所以不可被优化，也不会被埋掉。
    if comp.text_elements < budget['minText'] and density in ('B', 'C', 'D'):
        audit.findings.append(Finding(
            code='too-few-text-boxes', severity='minor', page=page.label(),
            message=f'{density} 类页面只有 {comp.text_elements} 个文本块，论证难以展开',
            fix='补充论点、论据或解释；如果确实只需要一句话，把它改成 A 类页面',
        ))
    sizes = [size for size in comp.type_sizes if size > 0]
    # `too-many-type-sizes` 退役的位置（R24 §3）：见上一条注释。留下的 `weak-size-contrast`
    # 问的是另一件事——前两级是不是差得太小——那不是计数，是读者确实能看见的关系。
    if len(sizes) >= 2:
        biggest, second = sizes[0], sizes[1]
        # Only a *close* top pair is a problem: 168 vs 160 is a mistake, while
        # 176 vs 112 is a deliberate jump even though the ratio looks small.
        if biggest > 0 and second / biggest > 0.86 and len(sizes) > 2:
            audit.findings.append(Finding(
                code='weak-size-contrast', severity='minor', page=page.label(),
                message=f'前两级字号只差 {((1 - second / biggest) * 100):.0f}%',
                # 原来写的是「把主标题再放大 1.5 倍」——一个具体倍数，等于把答案递出去。
                fix='工具量到的只是这个差值。168 对 160 是失误，176 对 112 是有意的跳跃，'
                    '两者在这里读到同一个数——差别在你想不想让读者看出这是两级',
            ))
    if comp.overlap_pairs > 0:
        pass  # reported per-pair in _check_overlap


def _density(page: Page) -> str:
    return getattr(page, 'density', 'B') or 'B'


def _text_share(page: Page) -> float:
    """The share of the frame taken by the page's text boxes, unioned.

    Union rather than sum, because two overlapping paragraphs do not occupy more of the
    page than their envelope: the question is "how much of the frame is type", not "how
    many rectangle areas do the text layers have between them". Computed on a coarse grid
    for the same reason `layout._painted_area` is — an exact polygon union would be a
    geometry library's job, and 160 columns is finer than any finding threshold.
    """
    boxes = [element for element in page.elements
             if element.kind in ('text', 'number') and not element.decorative
             and element.area > 0]
    if not boxes:
        return 0.0
    cols = 80
    rows = max(1, int(round(cols * CANVAS_H / CANVAS_W)))
    cell_w = CANVAS_W / cols
    cell_h = CANVAS_H / rows
    grid = bytearray(cols * rows)
    for element in boxes:
        x0, y0, x1, y1 = element.bounds()
        c0 = max(0, int(x0 // cell_w))
        c1 = min(cols - 1, int(x1 // cell_w))
        r0 = max(0, int(y0 // cell_h))
        r1 = min(rows - 1, int(y1 // cell_h))
        for row in range(r0, r1 + 1):
            base = row * cols
            for column in range(c0, c1 + 1):
                grid[base + column] = 1
    return sum(grid) / float(cols * rows)


def _ink_band(page: Page):
    """The vertical extent that holds the page's ink: ``(top, bottom)`` in design px.

    Measured on a **row profile** rather than on element boxes, because the question is
    where ink *is*, not where a declared rectangle sits: a text box whose height grew to
    fit a sentence it no longer contains still has a box, and a page whose boxes are
    spread but whose type is all at the bottom is the p14 defect.

    A row counts as inked when at least 1.5% of its width is covered by a non-decorative
    element's horizontal span. Decorative layers are excluded: a full-bleed plate or a
    grain field covers every row and would make every page look healthy, which is how this
    kind of measurement usually gets neutralised.
    """
    if not page.elements:
        return None
    rows = 180
    profile = bytearray(rows)
    for element in page.elements:
        if element.decorative or element.area <= 0:
            continue
        x0, y0, x1, y1 = element.bounds()
        if x1 <= x0:
            continue
        share = (min(x1, CANVAS_W) - max(x0, 0.0)) / CANVAS_W
        if share < 0.015:
            continue
        r0 = max(0, int(y0 / CANVAS_H * rows))
        r1 = min(rows - 1, int(y1 / CANVAS_H * rows))
        for row in range(r0, r1 + 1):
            profile[row] = 1
    hits = [index for index, value in enumerate(profile) if value]
    if not hits:
        return None
    return (hits[0] / rows * CANVAS_H, (hits[-1] + 1) / rows * CANVAS_H)


def _check_load(page: Page, audit: PageAudit) -> None:
    """Content load: is the page carrying enough to earn its place, or too much?"""
    density = _density(page)
    budget = DENSITY_BUDGET[density]
    chars = 0
    for element in page.elements:
        if element.kind != 'text' or element.decorative:
            continue
        chars += len(str(element.raw.get('text') or '').replace('\n', ''))
    if chars > budget['maxChars']:
        audit.findings.append(Finding(
            code='text-overload', severity='major', page=page.label(),
            message=(f'本页可读文字 {chars} 字，超出 {density} 类容量 '
                     f'{budget["maxChars"]}：读者无法在一页内消化'),
            fix='把内容拆成两页，或把细节降级为"要点 + 备注"，不要整体缩字号',
            evidence={'chars': chars, 'budget': budget['maxChars']},
        ))
    if density == 'A' and page.role not in ('cover', 'closing'):
        # An A page is allowed to be sparse, but not to be empty of meaning:
        # it must state one idea the reader can quote afterwards.
        if chars < 8:
            audit.findings.append(Finding(
                code='empty-page', severity='major', page=page.label(),
                message=f'A 类页面只有 {chars} 字，没有可被引述的观点',
                fix='至少保留一句完整的判断句，或把该页合并进相邻页',
                evidence={'chars': chars},
            ))


def _check_focus(page: Page, comp: Composition, audit: PageAudit) -> None:
    ratio = focal_ratio(comp)
    role = page.role
    # A full-bleed page has no off-centre focus by construction: the photograph
    # *is* the composition and it already covers the frame. Asking it to move its
    # focal point is asking it to stop being a full-bleed page.
    full_bleed = comp.coverage > 0.85
    if role in ('cover', 'statement', 'closing', 'section') and ratio < 0.05 and not full_bleed:
        audit.findings.append(Finding(
            code='weak-focal-point', severity='major', page=page.label(),
            message='视觉重心几乎落在正中',
            # 硬规矩 7：工具不指路。原来这里写着「把主视觉或大字号元素推向三分线」——
            # 一句会被逐页套用的构图指令，出自判据库，而这条码本身就是披露（R19 已论证
            # 偏置与破边是手法）。它该做的是把量到的事说清，并明说它不判决。
            fix='工具只量到一件事：构图重心离画布中心很近。'
                '对称页、碑式页、通栏页都会这样——那是手法，不是缺陷。'
                '说不出理由再动它，说得出理由这条可以不理',
        ))
    if role in ('data', 'diagram') and ratio < 0.03 and comp.coverage < 0.5:
        audit.findings.append(Finding(
            code='unclear-hierarchy', severity='minor', page=page.label(),
            message='数据页缺少明确的视觉主角，图表与文字权重接近',
            fix='工具量到图表与文字的权重接近。这一页若本来就不该有主角'
                '（两件事并列、谁也不服从谁），可以不理',
        ))
    quadrant_max = max(comp.fill_quadrants) if comp.fill_quadrants else 0
    if quadrant_max > 0.72 and comp.coverage > 0.55:
        audit.findings.append(Finding(
            code='quadrant-clump', severity='minor', page=page.label(),
            message=f'{(quadrant_max * 100):.0f}% 的内容落在同一个象限',
            # 同上：原来是「把次要信息移到对角，或用大留白建立呼吸区」，两句都是版式答案。
            fix='工具只量到一件事：重量偏在一个角上。'
                '一角压住半页留白是一个成立的构图——「这一页的主张是不是就在那个角里？」'
                '是，就不用动；不是，这条才值一次改动',
        ))
    # **A page can be certified clean while three quarters of it are blank.**
    #
    # The p14 defect, found by looking at a contact sheet rather than at any report: its
    # eleven layers (three numerals on one baseline) were filtered out by a `keep` list in
    # the fixture's own build script, so the page rendered as three paragraphs of caption
    # plus a chain line — **760 of 900 pixels of white** — and *no finding fired*. Every
    # rule in this file measures what is on the page; nothing measured where the ink sits
    # in aggregate, so "the ink is all in the bottom eighth" had no name.
    #
    # **The code is `underfilled`, not a new one.** The 104 are frozen (has G8), and the
    # Director's ruling 3 keeps new codes for R17 to submit — so this reuses the code that
    # already means "this page carries too little for the space it takes", and carries the
    # specific diagnosis in the `diagnostic` key the way R14's number-read checks do. A
    # page that is *sparse* (low coverage) and a page whose ink is *confined to a band*
    # (normal coverage, wrong place) are two causes with one consequence, which is what a
    # shared code is for.
    #
    # Thresholds: the ink's bounding band must cover at least 45% of the frame's height (a
    # poster with one deep object and a footer still clears it), and the band's top must not
    # be below 55% of the frame (the object must start in the upper half, or the page reads
    # as a page that lost its top). `minimal` and `quote` are exempt by **role** — those
    # pages *are* one line of type and a lot of air, by intent, and the exemption is a
    # declaration the page made rather than a measurement.
    band = _ink_band(page)
    if band and role not in ('minimal', 'quote') and comp.coverage > 0.05:
        top, bottom = band
        height_share = (bottom - top) / CANVAS_H
        if height_share < 0.45 and top > CANVAS_H * 0.55:
            finding = Finding(
                code='underfilled', severity='major', page=page.label(),
                message=(f'全页的墨只占画布高度的 {height_share * 100:.0f}%，'
                         f'且从 y={top:.0f} 才开始（画布 {CANVAS_H:.0f} 高）—— '
                         '上半页是空的，页面读起来像丢了一半'),
                # 原来写的是「把主视觉或大字号元素提升到上半页，或让页面只承担
                # 一部分内容」——两条都是版式答案。留下的是那个事实和那个判断。
                fix='工具量到的是墨的落处，不是这一页对不对。'
                    '下半页压住一个轻的上半页是一个成立的构图——'
                    '「读者翻过来第一眼看见的东西，是这一页想让他先看见的那个吗？」',
                evidence={'diagnostic': 'focus-band',
                          'bandTop': round(top, 1), 'bandBottom': round(bottom, 1),
                          'heightShare': round(height_share, 3),
                          'coverage': round(comp.coverage, 3)},
            )
            audit.findings.append(finding)


def _page_surface_for_audit(page: Page, dna) -> str | None:
    """The colour this page is actually painted on, for contrast arithmetic.

    **Two functions answered "what is the background" and only one of them was right.**
    `_page_background` reads `page.background` and falls back to `dna.background` — the
    *paper*. `scene._page_surface` knows the page may paint its own full-canvas ground or a
    veil, and returns what the reader actually sees. The render path has always used the
    second one; `_contrast_from_declared` (new) used the first.

    Measured on a one-page spec: `#F3EFE6` body text at 17px on a `#12100E` ground, whose box
    bleeds 14px past the edge. No rect contains it (it crosses the frame), the page has no
    image, so the declared path fell back to the paper colour and computed **1.0:1** — a
    major on a page that `compose` scores at 16.56:1. The criterion was comparing pale type
    against the paper it is deliberately not printed on.

    Falling back to `_page_background` on any error keeps the old behaviour rather than
    inventing a surface: if the scene cannot name one, the paper colour is a known answer.
    """
    from .scene import _page_surface
    try:
        return _page_surface(page, dna)
    except Exception:                                  # noqa: BLE001
        return _page_background(page, dna)


def _contrast_severity(ratio: float, size: float) -> str:
    """One rule, one place. Both contrast branches used to spell it out separately.

    Two copies of a rule is how this repo lost three census digits: `_codes.py` and
    `_r21_codes.py` each carried their own version of "a code contains a hyphen", and only
    one of them got fixed. The declared branch and the pixel branch measure the same thing
    about the same text, so they must rank it the same way.
    """
    if ratio < MIN_CONTRAST_FLOOR:
        return 'blocker'
    return 'major' if size < 28 else 'minor'


def _check_contrast(page: Page, dna, audit: PageAudit, rendered: str | None) -> None:
    background = _page_surface_for_audit(page, dna)
    if rendered and os.path.exists(rendered):
        _contrast_from_pixels(page, audit, rendered, background, dna)
        return
    _contrast_from_declared(page, audit, background, dna)


def _overlaps_image(page: Page, element) -> bool:
    """Does this box sit on top of a photograph?

    A picture is not a fill: its colour changes across its own area, so "the surface
    behind this word" has no single answer and any number computed from a rect or the page
    ground is a guess dressed as a measurement. Measured on `community c10`: four `#D2604A`
    labels score 4.69:1 against the page ground — passing — while the render puts them on
    the photograph at 3.95:1. `check` said fine; the projection did not.
    """
    ex0, ey0, ex1, ey1 = element.bounds()
    for other in getattr(page, 'elements', []) or []:
        if other.kind != 'image' or other is element:
            continue
        ox0, oy0, ox1, oy1 = other.bounds()
        if min(ex1, ox1) - max(ex0, ox0) > 1.0 and min(ey1, oy1) - max(ey0, oy0) > 1.0:
            return True
    return False


def _contrast_from_declared(page: Page, audit: PageAudit, fallback_bg: str | None,
                            dna) -> None:
    """The contrast a deck can prove **without rendering it**, and nothing more.

    **写作阶段看不见对比度，是这个插件最贵的一个盲区。** `_contrast_from_pixels` 要一张
    渲染图：作者写完 spec 跑 `check`，13 处投影上读不清的字一处都不报；等他 compose 完
    （12 页 ≈ 15 秒）报告才把话说出来，那时稿子已经"交"了。实测同一个 deck：不渲染
    `major 0`，渲染后 `major 13`。

    但"不渲染就完全不算"是过头了。有两类字，纯算术就能算准，而且不会重现当年那 15 条
    假阳性（假阳性全部来自"拿页面底色去比一个其实压在卡片/色条/图上的字"）：

    1. **被一个纯色 rect 完全包住的字** —— `_rect_behind` 已经把那个 rect 找出来了，
       它就是这块字的表面色。压在卡片里的标签、色块上的数字，都属这一类。
    2. **整页没有任何图片的字** —— 页面底色就是它真实所在的表面。图上叠字不算，因为
       字可能落在图的任何位置。

    两条都不满足的字（压在渐变、图形、图片上，或只被 rect 部分包住）**继续沉默**，
    并计入 `contrastUnverified`：说是"没量"，不是"没问题"。渲染路径照旧覆盖全部字。

    这条分支报出的 finding 带 `inkSource: 'declared'` 与 `surface` 两个证据，所以作者
    能一眼看出"这是用声明的颜色算的，还没被像素确认过"。
    """
    from .scene import _rect_behind

    has_image = any(element.kind == 'image' for element in page.elements)
    unchecked = 0
    for element in page.elements:
        if element.kind != 'text':
            continue
        size = float(element.raw.get('size') or 24)
        if size < 12:
            continue
        ink = _declared_ink(element, dna)
        if not ink:
            unchecked += 1
            continue
        # 压在照片上的字：表面随图片内容变化，"页面底色"不是它的背景。算出来的是一个
        # 猜数，而猜数比沉默更坏——它让人以为已经量过了。
        if _overlaps_image(page, element):
            unchecked += 1
            continue
        surface = _rect_behind(page, element)
        source = 'rect'
        if not surface:
            if has_image:
                # 页面有图，这块字又不在图的范围内：仍然不敢用页面底色，图可能压着它
                # 的邻接区域，而边界上的颜色不是页面底色。
                unchecked += 1
                continue
            surface = fallback_bg
            source = 'page'
        if not surface:
            unchecked += 1
            continue
        ratio = contrast_ratio(ink, surface)
        threshold = MIN_CONTRAST_LARGE if size >= 28 else MIN_CONTRAST_BODY
        if ratio >= threshold - 0.05:
            continue
        audit.findings.append(Finding(
            code='low-contrast',
            severity=_contrast_severity(ratio, size),
            page=page.label(),
            message=(f'{element.label()} 与其所在区域的对比度仅 {ratio:.1f}:1'
                     f'（需 ≥ {threshold}，字号 {size:.0f}）'),
            fix='提高文字亮度、给文字加暗底，或把图/渐变压暗后重排',
            evidence={'contrast': round(ratio, 2), 'source': 'declared',
                      'ink': ink, 'background': surface,
                      'surface': source,
                      'inkSource': 'declared',
                      'note': '几何可证：字被纯色矩形包住' if source == 'rect'
                              else '几何可证：整页无图片'},
        ))
    if unchecked:
        audit.metrics['contrastUnverified'] = True
        audit.metrics['contrastUnverifiedCount'] = unchecked


def _worst_window_contrast(image, box, ink: str, scale_x: float, scale_y: float) -> float | None:
    """在一块不均匀的底上，找出**最差的那一块**的对比度。

    把文字盒切成 6×4 小格（每格够放一两个字），逐格取底色，算对比度，取最小。

    **为什么是最小值而不是平均值。** 读者读那块字的时候，读到什么程度取决于**最差的
    那一片**：一片 8:1 的亮纸配一片 1:1 的黑缝，读者不是"平均 4.5:1"，而是"有几个字
    根本看不见"。

    **但"格子里有什么"必须排除字形。** 我第一次写这一条时直接用了格内像素的中位数，
    结果 13 个纯色页全部被报成 blocker：一个 21px 的标题在一格里几乎占满，那格的
    "中位数"就是字的颜色，于是算出「黑压黑 1:1」。**那不是判据，那是判据在量自己。**

    排除办法：丢掉与声明墨色距离小于 `_GLYPH_TOLERANCE` 的像素（它们是笔画），
    剩下的才是底。一格丢掉一半以上说明这一格基本是字，跳过它——它对"底有多暗"
    没有话说。
    """
    from .common import parse_color

    try:
        ink_rgb, _ = parse_color(ink)
        ink_rgb = (int(ink_rgb[0] * 255), int(ink_rgb[1] * 255), int(ink_rgb[2] * 255))
    except Exception:                                    # noqa: BLE001
        ink_rgb = None

    bx0, by0, bx1, by1 = box
    cols, rows = 6, 4
    cw = max(1, (bx1 - bx0) // cols)
    ch_ = max(1, (by1 - by0) // rows)
    worst = None
    for cx in range(cols):
        for cy in range(rows):
            x0 = bx0 + cx * cw
            y0 = by0 + cy * ch_
            x1 = min(bx1, x0 + cw)
            y1 = min(by1, y0 + ch_)
            if x1 - x0 < 4 or y1 - y0 < 4:
                continue
            samples = []
            for xx in range(x0, x1, max(1, (x1 - x0) // 10)):
                for yy in range(y0, y1, max(1, (y1 - y0) // 8)):
                    samples.append(image.getpixel((xx, yy)))
            if len(samples) < 8:
                continue
            if ink_rgb is not None:
                kept = [p for p in samples if _colour_distance(p, ink_rgb) > _GLYPH_TOLERANCE]
                # 一格大半是笔画：它没有在回答"底有多暗"
                if len(kept) < len(samples) * 0.35:
                    continue
                samples = kept or samples
            order = sorted(samples, key=_rel_luma)
            mid = order[len(order) // 2]
            bg = '#%02X%02X%02X' % (int(mid[0]), int(mid[1]), int(mid[2]))
            ratio = contrast_ratio(ink, bg)
            if worst is None or ratio < worst:
                worst = ratio
    return worst


def _colour_distance(a, b) -> float:
    """两个 RGB 的欧氏距离（0–441）。够用来分"这是笔画"和"这是底"。"""
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5



def _rel_luma(rgb) -> float:
    def ch(s):
        s /= 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(rgb[0]) + 0.7152 * ch(rgb[1]) + 0.0722 * ch(rgb[2])


def _contrast_from_pixels(page: Page, audit: PageAudit, image_path: str,
                          fallback_bg: str, dna=None) -> None:
    """Measure the *local* background behind each text box, in colour.

    Two mistakes are easy here and both produce confident nonsense.

    *Reading the ink from the render* fails on any real text box: a 14px label in
    a 600px frame covers about two percent of its own area, so whatever extreme
    of the histogram you sample is background, not glyph. The ink colour is
    already known — the author declared it — so it is taken from the spec and only
    the background is measured.

    *Reading luminance only* collapses hue: accent orange on near-black converts
    to a mid grey scoring 3.5:1 while the actual colour pair scores 5.5:1, which
    would push a designer to desaturate a legible deck to satisfy a measurement
    artefact. So the background is sampled as RGB.
    """
    try:
        image = Image.open(image_path).convert('RGB')
    except Exception:
        return
    scale_x = image.width / CANVAS_W
    scale_y = image.height / CANVAS_H
    for element in page.elements:
        if element.kind != 'text':
            continue
        size = float(element.raw.get('size') or 24)
        if size < 12:
            continue
        declared_ink = _declared_ink(element, dna)
        ink = declared_ink or fallback_bg
        box = (max(0, int(element.x * scale_x)), max(0, int(element.y * scale_y)),
               min(image.width, int((element.x + element.w) * scale_x)),
               min(image.height, int((element.y + element.h) * scale_y)))
        width_px, height_px = box[2] - box[0], box[3] - box[1]
        if width_px < 8 or height_px < 8:
            continue

        # Sample a thin border ring: it is inside the author's box (so it is the
        # surface the text actually sits on) but outside the glyph area.
        inset_x = max(1, min(3, width_px // 20))
        inset_y = max(1, min(3, height_px // 8))
        ring: list[tuple[int, int, int]] = []
        step = max(1, width_px // 40)
        for x in range(box[0], box[2], step):
            for y in (box[1] + inset_y, box[3] - 1 - inset_y):
                if 0 <= y < image.height:
                    ring.append(image.getpixel((x, y)))
        for y in range(box[1], box[3], max(1, height_px // 12)):
            for x in (box[0] + inset_x, box[2] - 1 - inset_x):
                if 0 <= x < image.width:
                    ring.append(image.getpixel((x, y)))
        if not ring:
            continue

        def luma(rgb) -> float:
            def ch(s):
                s /= 255.0
                return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
            return 0.2126 * ch(rgb[0]) + 0.7152 * ch(rgb[1]) + 0.0722 * ch(rgb[2])

        ordered = sorted(ring, key=luma)
        # the background is the *modal* level, not an extreme: take the middle 50%
        # of the ring so a stray border or a neighbouring glyph cannot decide it
        back = ordered[len(ordered) // 4: max(len(ordered) // 4 + 1, len(ordered) * 3 // 4)]
        r = sum(p[0] for p in back) / len(back)
        g = sum(p[1] for p in back) / len(back)
        b = sum(p[2] for p in back) / len(back)
        bg = '#%02X%02X%02X' % (int(round(r)), int(round(g)), int(round(b)))

        # **底是不是均匀的——这件事必须在取中位数前后都问一遍。**
        #
        # 用**整个文字盒**量，不是只用那圈：边缘圈恰好避开字形，也就恰好避开了
        # 字形压着的那片最暗的地方。实测《台账》p08：边缘圈跨 0.912，全盒也跨 0.912
        # ——这一次两者相同，但那是运气；一个有渐变的色块可以在圈上很平、在中间很花。
        whole = []
        for xx in range(box[0], box[2], max(1, (box[2] - box[0]) // 24)):
            for yy in range(box[1], box[3], max(1, (box[3] - box[1]) // 12)):
                whole.append(image.getpixel((xx, yy)))
        whole_l = sorted(luma(p) for p in whole) if whole else []
        varied = (whole_l[-1] - whole_l[0]) if whole_l else 0.0

        ratio = contrast_ratio(ink, bg)
        threshold = MIN_CONTRAST_LARGE if size >= 28 else MIN_CONTRAST_BODY
        if ratio < threshold - 0.05:
            audit.findings.append(Finding(
                code='low-contrast', severity=_contrast_severity(ratio, size),
                page=page.label(),
                message=(f'{element.label()} 与其所在区域的对比度仅 {ratio:.1f}:1'
                         f'（需 ≥ {threshold}，字号 {size:.0f}）'),
                fix='提高文字亮度、给文字加暗底，或把图/渐变压暗后重排',
                evidence={'contrast': round(ratio, 2), 'source': 'rendered',
                          'ink': ink, 'background': bg,
                          # Provenance, so "this ratio is wrong" is answerable in one
                          # look: which box, how many samples, and whether the ink was
                          # the author's declaration or a fallback we guessed.
                          'box': [int(box[0]), int(box[1]),
                                  int(box[2] - box[0]), int(box[3] - box[1])],
                          'samplePoints': len(ring),
                          'declaredInk': declared_ink,
                          'inkSource': 'declared' if declared_ink else 'fallback'},
            ))

        # ---- 不均匀的底：**这条检测还没做完，先关掉** ----------------------
        #
        # 要解决的问题是真的、也实测到了：中位数在照片上是个谎。
        # 《台账》p08 一块 15px 正文压在纸的照片上，盒内亮度从 0.001 跨到 0.913，
        # 中位读数 4.2:1 看着过关，可有的字落在 1:1 的黑缝上。
        #
        # **但我的实现错了两轮，两轮都栽在同一件事上：分不清"底"和"笔画"。**
        #   一、直接取格内中位数 → 13 个纯色页全报 blocker，21px 标题量出「黑压黑 1.8:1」，
        #      那 1.8 是字自己。
        #   二、按与墨色的距离排除笔画 → 抗锯齿边缘是灰的，离纯黑超过阈值，
        #      照样被算进底。同一个标题仍然报 1.8:1。
        #
        # 正确的做法不是"逐格猜底"，而是**取文字外圈的衬底**（和 `_contrast_from_pixels`
        # 上半段同一套取样，那一段是对的），再问"这圈衬底的均匀度够不够"。
        # 那是一个不同的算法，不是改一个阈值。
        #
        # **一条会误报 40 次的判据比没有判据更坏**：它教作者忽略这一栏，
        # 而这一栏本该是这本册子最要紧的一条。所以这里选择不发，并把原因留在这儿。
        # `_worst_window_contrast` 与 `_UNEVEN_GROUND_LUMA` 先留着，下一轮重写时用。
        _ = varied



def _declared_ink(element: Element, dna) -> str | None:
    """The colour the author set, resolved to hex."""
    raw = element.raw
    value = raw.get('color')
    if value is None and isinstance(raw.get('runs'), list):
        for paragraph in raw['runs']:
            runs = paragraph if isinstance(paragraph, list) else [paragraph]
            for run in runs:
                if isinstance(run, dict) and run.get('color'):
                    value = run['color']
                    break
            if value:
                break
    if isinstance(value, dict):
        value = value.get('color')
    if not isinstance(value, str) or not value:
        return None
    if value.startswith('#'):
        return value
    if len(value) in (6, 8) and all(c in '0123456789abcdefABCDEF' for c in value):
        return '#' + value
    return dna.color(value) if dna is not None else None


def _check_image_sets(page: Page, audit: PageAudit) -> None:
    """一页有 ≥2 张图、且它们连成一条时，边、间距、裁切比必须一致。

    **它不要求一页放几张图。** 张数由作者判断，这是构图的一部分，不是判据的事。
    这条只在「已经放了 ≥2 张、并且它们视觉上连成一条」时说话——那时读者会拿它们
    互相比：边上差 3px、缝宽差 7px、两张裁得松紧不同，都会看成手抖。

    只报事实，三条都可量：边是否对齐、缝是否等宽、同尺寸的两张裁切比是否一致。
    """
    images = [element for element in page.elements if element.kind == 'image']
    if len(images) < 2:
        return
    meta = []
    for element in images:
        source = element.raw.get('_resolved_src')
        src_w = src_h = 0
        if source and os.path.exists(str(source)):
            try:
                with Image.open(source) as handle:
                    src_w, src_h = handle.size
            except Exception:                          # noqa: BLE001
                src_w = src_h = 0
        crop = 0.0
        if src_w and src_h and element.w and element.h:
            scale = max(element.w / src_w, element.h / src_h)
            crop = 1.0 - (element.w / scale) * (element.h / scale) / (src_w * src_h)
        meta.append({'el': element, 'crop': crop})
    meta.sort(key=lambda item: item['el'].x)

    # 一条「图组」= 竖直方向过半重叠 + 水平缝 < 80px + **画幅规格同档**的连续若干张
    #
    # 第三条是判据的止损线。三张画幅（竖 270×360、方 296×296、横 588×245）并排放在
    # 一页画廊上，顶边差 100px、缝宽 22/32 —— 几何上完全满足前两条，但它们是三件各自
    # 成篇的作品，不是同一个格阵里的成员。竖构图挨着横幅，读者不会去比顶边；把它们判成
    # 「没对齐」，等于要求作者把每张画裁成同一个尺寸，而裁成同一个尺寸正是这套装置
    # 存在的反面。规格差到 15% 以上就不成组，各自放置。
    runs: list[list[dict]] = []
    for item in meta:
        placed = False
        if runs:
            prev = runs[-1][-1]['el']
            current = item['el']
            shorter = min(prev.h, current.h)
            taller = max(prev.h, current.h)
            overlap = min(prev.y + prev.h, current.y + current.h) - max(prev.y, current.y)
            gap = current.x - (prev.x + prev.w)
            same_scale = taller > 0 and (shorter / taller) >= 0.85
            if same_scale and shorter > 0 and overlap >= 0.6 * shorter and gap < 80:
                runs[-1].append(item)
                placed = True
        if not placed:
            runs.append([item])

    for run in runs:
        if len(run) < 2:
            continue
        elements = [item['el'] for item in run]
        tops = [element.y for element in elements]
        bottoms = [element.y + element.h for element in elements]
        # 两对边都要对齐：顶边齐而底边不齐，就是高低不齐——`min` 会把这种情形
        # 判成"至少有一条边齐"，于是三张图里第三张矮 5px 也静默通过。
        edge_slack = max(max(tops) - min(tops), max(bottoms) - min(bottoms))
        gaps = [round(run[index + 1]['el'].x - (run[index]['el'].x + run[index]['el'].w), 2)
                for index in range(len(run) - 1)]
        gap_slack = (max(gaps) - min(gaps)) if gaps else 0.0
        heights = [element.h for element in elements]
        widths = [element.w for element in elements]
        crops = [item['crop'] for item in run]
        same_height = max(heights) - min(heights) <= 2
        # **同一张原图切成的几片，裁切比本来就该不同**——那是"分镜"，不是不一致。
        # 只有来自不同素材的几张图，才有"裁得松紧不一"这回事。
        sources = {(item['el'].raw or {}).get('_resolved_src') for item in run}
        same_source = len(sources) == 1
        crop_slack = (max(crops) - min(crops)) if (same_height and not same_source) else 0.0
        size_slack = (max(widths) - min(widths)) if same_height else 0.0

        problems = []
        if edge_slack > 2:
            problems.append(f'边不对齐（差 {edge_slack:.1f}px）')
        if gap_slack > 2:
            problems.append(f'缝不等宽（{"/".join(f"{gap:g}" for gap in gaps)}）')
        if same_height and size_slack > 2:
            problems.append(f'同高不同宽（{"/".join(f"{width:g}" for width in widths)}）')
        if same_height and crop_slack > 0.02:
            problems.append(f'裁切比不一致（{"/".join(f"{crop:.2f}" for crop in crops)}）')
        if not problems:
            continue
        worst = max(edge_slack, gap_slack, size_slack)
        names = '、'.join(element.label() for element in elements)
        audit.findings.append(Finding(
            code='image-set-misaligned',
            severity='major' if worst > 4 else 'minor',
            page=page.label(),
            message=f'{names} 连成一条图组，但{ "；".join(problems) }',
            fix='同一条图组共用一条基准边、一个缝宽；要不同尺寸就拉开距离，别贴着排',
            evidence={'pages': [element.label() for element in elements],
                      'edgeSlack': round(edge_slack, 2), 'gaps': gaps,
                      'widths': widths, 'crops': [round(crop, 3) for crop in crops]},
        ))


def _check_image_slices(page: Page, audit: PageAudit) -> None:
    """同一张原图切成几片、片间还留缝：读者看不出为什么要切。

    「一页多图」成立的唯一条件是每一格是**不同的素材**，或者每一格承担**不同的
    一句话**。同一张照片切 N 刀，得到的是 N−1 条缝——缝就是这种做法的产物，它
    不携带任何信息，只会在投影上被看成"照片印坏了"或"边框没对齐"。

    这条只说事实、只报 info：切片本身可以是有意的（连续画面、印刷分色、全景），
    所以它不进 regenerate，也不逼作者合并。它只是把"这两条缝没有任何格在承担
    不同的话"这件事说出来。
    """
    by_source: dict[str, list[Element]] = {}
    for element in page.elements:
        if element.kind != 'image':
            continue
        source = str((element.raw or {}).get('_resolved_src') or '')
        if source:
            by_source.setdefault(source, []).append(element)
    for source, group in by_source.items():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=lambda element: (element.y, element.x))
        gaps = []
        for first, second in zip(ordered, ordered[1:]):
            gaps.append(max(second.y - (first.y + first.h),
                            second.x - (first.x + first.w)))
        if not any(gap > 2 for gap in gaps):
            continue
        names = '、'.join(element.label() for element in ordered)
        audit.findings.append(Finding(
            code='image-sliced-with-gaps', severity='info', page=page.label(),
            message=(f'{names} 是同一张原图切成的 {len(ordered)} 片，片间留了缝：'
                     f'切开不产生新信息，缝会读成瑕疵'),
            fix='要么接死不留缝，要么每一格换一张不同的素材',
            evidence={'source': os.path.basename(source), 'slices': len(ordered),
                      'gaps': [round(gap, 1) for gap in gaps]},
        ))


def _check_images(page: Page, audit: PageAudit, rendered: str | None) -> None:
    for element in page.elements:
        if element.kind != 'image':
            continue
        source = element.raw.get('_resolved_src')
        if not source or not os.path.exists(str(source)):
            continue
        try:
            with Image.open(source) as image:
                src_w, src_h = image.size
        except Exception:
            continue
        if src_w < 8 or src_h < 8:
            continue
        box_ratio = element.w / element.h if element.h else 1.0
        src_ratio = src_w / src_h
        distortion = max(box_ratio / src_ratio, src_ratio / box_ratio)
        # A wide banner crop of a portrait image is a deliberate editorial device
        # (a *slice* through the subject), not a mistake, as long as the author
        # declared the crop or the element is a full-width band.
        cropped_on_purpose = (bool(element.raw.get('crop'))
                              or element.raw.get('fit') in ('cover', 'slice')
                              or element.w / CANVAS_W > 0.6)
        if distortion > 2.6 and element.raw.get('mask') in (None, 'rect', 'none') \
                and not cropped_on_purpose:
            audit.findings.append(Finding(
                code='image-aspect-distortion', severity='major', page=page.label(),
                message=f'{element.label()} 的原始比例 {src_ratio:.2f} 与框体比例 '
                        f'{box_ratio:.2f} 相差过大，图片会被明显裁切或拉伸',
                fix='调整框体比例接近原图，或改用 "mask": "ellipse" 做形状裁切',
                evidence={'sourceRatio': round(src_ratio, 2), 'boxRatio': round(box_ratio, 2)},
            ))
        if src_w < element.w * 0.9:
            # Is this a *upscale* or a *ground*? The measure is device pixels per image
            # pixel at the deliverable's raster width, not design units per source
            # unit. A 1280pt full-bleed over a 1024px source is 1.25 design units per
            # source pixel, which sounds like upscaling and is in fact 1600/1024 =
            # 1.56 — and that is the number the finding should name.
            #
            # **One limit: 1.0.** Round 10 exempted full-bleed grounds up to 1.75
            # ("under 1.4 device pixels of stretch is invisible at projection
            # distance, and the deck's four findings were 1.56, 1.78 and 2.2, so only
            # the last two are worth naming"). That reasoning was about the *deck*,
            # not about the rule: it chose a threshold that would leave the two worst
            # findings standing and dismissed the rest by construction. A picture that
            # covers the frame is still a picture being stretched, and 1.56 and 1.78
            # both soften visibly on a 1600px export — the same defect as 2.2, only
            # smaller. The unit fix (device pixels, not design units) is correct and
            # stays; the *tolerance* was a decision to stop reporting, and it is
            # withdrawn here. The honest consequence is that the deck falls back a
            # point or two as those findings return.
            device_per_source = (element.w * RENDER_WIDTH / CANVAS_W) / src_w
            limit = 1.0
            if device_per_source > limit:
                audit.findings.append(Finding(
                    code='image-upscaled', severity='minor', page=page.label(),
                    message=(f'{element.label()} 在 1600px 输出下等于原图的 '
                             f'{device_per_source:.1f} 倍，会发虚'),
                    fix='换更高分辨率素材，或缩小图片占位',
                    evidence={'sourceWidth': src_w,
                              'devicePixels': round(element.w * RENDER_WIDTH / CANVAS_W, 1),
                              'ratio': round(device_per_source, 2),
                              # Kept in the evidence even though it no longer
                              # changes the limit: the ratio a reader needs in order
                              # to judge the picture is "how much of the frame does it
                              # cover", and dropping the flag would lose that without
                              # making the finding stricter.
                              'bleedGround': bool(element.raw.get('bleed'))
                                             or element.area > (CANVAS_W * CANVAS_H * 0.55)},
                ))
        if element.raw.get('effect') is None and element.raw.get('duotone'):
            pass


def _check_blank(page: Page, audit: PageAudit, rendered: str | None) -> None:
    if not rendered or not os.path.exists(rendered):
        return
    try:
        image = Image.open(rendered).convert('L')
    except Exception:
        return
    histogram = image.histogram()
    total = sum(histogram) or 1
    dominant = max(histogram) / total
    # The question is "did the elements draw?", not "is this page mostly one colour?".
    # A full-bleed ground with one enormous word is 99.4% one colour and is a *good*
    # page; at 0.985 this check condemned exactly the loudest pages in the deck. A page
    # that really failed to draw is uniform to rounding (0.999+), so that is the line.
    if dominant > 0.999:
        audit.findings.append(Finding(
            code='blank-page', severity='blocker', page=page.label(),
            message=(f'渲染结果几乎是纯色（非背景像素不足 '
                     f'{(1 - dominant) * 100:.2f}%），元素很可能没有画出来'),
            fix='检查元素坐标是否在画布内、颜色是否与底色相同',
            evidence={'dominantShare': round(dominant, 4),
                      'foregroundShare': round(1 - dominant, 6)},
        ))


def _check_font_installed(spec: Spec, audits: dict[str, PageAudit]) -> None:
    """Is every family this deck names actually installed on the machine?

    **名字对上了，不等于字画得出来。** `font-not-in-dna` 比的是名字：某个族在不在 DNA
    声明的集合里。它能证明作者没写错名字，证明不了渲染时真有这个字。所以一份 spec 可以
    过完所有判据，然后在 PowerPoint 里整篇被替换成别的族——作者按 MiSans 的宽度量的盒子、
    按 HarmonyOS 的字高定的行距，全部作废，而判据一个字没说。

    这条判据填的就是那个洞，而且它只在**能确定**时说话：

    * 族名解析不到（`font_table.resolve` 没有候选）→ blocker。整篇都会换字，不是风格问题。
    * 字体目录扫不出来（集合为空）→ 不说话。机器状态不明时报错是拿作者的 deck 背锅。
    * 只有变体缺失（要 bold 但只有 Regular）→ 不说话。装了 Regular 的机器画得出这个族，
      合成粗体是渲染器的选择，不是缺字体。

    量和渲染走同一个解析器（`font_table`），所以这条不会和实际换不换字分家。
    """
    from . import font_table

    try:
        installed = font_table.families() or []
    except Exception:                                   # noqa: BLE001
        return
    if not installed:
        # 扫描失败和"一个字体都没装"在返回值上分不开。两种情况下都不该把结论扣在
        # 作者头上：`font-not-in-dna` 仍然在查名字，这条保持沉默。
        return

    dna = spec.dna
    named: set[str] = set()
    for family in (dna.fonts or {}).values():
        if family:
            named.add(str(family))
    for page in spec.pages:
        for element in page.elements:
            if element.kind not in ('text', 'number'):
                continue
            family = element.raw.get('font')
            if family:
                named.add(str(family))
    # 角色名不是族名：先让 DNA 把它解析成真族名，再查这个族装没装。
    resolved: set[str] = set()
    for name in named:
        if name in ROLE_NAMES:
            target = dna.font(name)
            if target:
                resolved.add(str(target))
            continue
        resolved.add(name)

    missing = []
    for family in sorted(resolved):
        try:
            if not font_table.resolve(family):
                missing.append(family)
        except Exception:                               # noqa: BLE001
            continue
    if not missing:
        return
    audits.setdefault('deck', PageAudit(page='deck', role='deck')).findings.append(Finding(
        code='font-not-installed',
        severity='blocker',
        page='deck',
        message=f'这些字体在本机装不上：{", ".join(missing[:4])}'
                + ('…' if len(missing) > 4 else '')
                + ' —— 渲染时会被替换，作者按原字宽量的盒子全部作废',
        fix='装上这些字体族，或把 deck.dna.fonts 改成这台机器上有的族；'
            '`python engine/pptc/font_table.py` 列出可用族',
        evidence={'missing': missing, 'installedCount': len(installed)},
    ))


# **The families that cost nothing to pick.** Every one of these is installed with the
# operating system, which is exactly why a deck that uses them reads as "nobody chose a
# typeface": the shape of the letters is the shape of everyone's letters. A deck can be
# perfectly legible, correctly composed, and still carry no identity in its type.
#
# This list is deliberately *families only* — it names the default so the author can see
# they took it. It never names what to use instead. That is the skill's job and the author's
# decision; a criterion that shipped a replacement list would be handing out a template.
_OS_DEFAULT_FAMILIES = {
    # Windows — CJK
    'microsoft yahei', '微软雅黑', 'msyh', 'simsun', '宋体', 'nsimsun', 'simhei', '黑体',
    'microsoft jhenghei', '微软正黑体', 'dengxian', '等线', 'kaiti', '楷体', 'fangsong',
    '仿宋', 'fzshuti', 'fzyaoti',
    # macOS — CJK
    'pingfang sc', '苹方', 'pingfang tc', 'hiragino sans gb', '冬青黑体', 'stheiti',
    'heiti sc', 'heiti tc', 'songti sc', 'kaiti sc',
    # Latin defaults, both platforms
    'arial', 'arial black', 'helvetica', 'helvetica neue', 'calibri', 'cambria',
    'times new roman', 'georgia', 'verdana', 'tahoma', 'segoe ui', 'segoe ui variable',
    'trebuchet ms', 'courier new', 'consolas', 'cascadia code', 'cascadia mono',
    'menlo', 'monaco', 'sf pro', 'sf pro text', 'sf pro display', 'system-ui',
}


def _check_font_is_default(spec: Spec, audits: dict[str, PageAudit]) -> None:
    """Did this deck's typeface get chosen, or did it default?

    **The gap this fills, with the measurement that found it.** A deck written from the
    skill alone in a closed room produced an original palette — not one of the eight hex
    values in the skill body, and no overlap with any archived deck — and then declared
    `display/body: Microsoft YaHei`, `mono: Consolas`. Both installed, so
    `font-not-installed` was silent and every criterion passed. The palette had been
    designed; the typeface had been taken off the shelf.

    **Why `info` and not a defect.** A default family is not a lie and not unreadable. This
    report says one true thing — "these roles are using an operating-system family" — and
    stops there. Whether that is acceptable depends on the occasion: a two-page internal
    memo can live on YaHei; a launch deck cannot.

    **Why it names no replacement.** The moment this file recommends a family, that family
    becomes the answer every deck uses, and the next audit has to be written to catch *it*.
    The list is a list of defaults, not a list of good fonts.
    """
    dna = spec.dna
    by_role: dict[str, str] = {}
    for role, family in (dna.fonts or {}).items():
        if family and str(family).strip().lower() in _OS_DEFAULT_FAMILIES:
            by_role[str(role)] = str(family)
    # A layer can name a family directly instead of going through a role.
    loose: set[str] = set()
    for page in spec.pages:
        for element in page.elements:
            if element.kind not in ('text', 'number'):
                continue
            family = element.raw.get('font')
            if not family or str(family) in ROLE_NAMES:
                continue
            if str(family).strip().lower() in _OS_DEFAULT_FAMILIES:
                loose.add(str(family))
    if not by_role and not loose:
        return

    parts = [f'{role} → {family}' for role, family in sorted(by_role.items())]
    parts += [f'图层直写 → {family}' for family in sorted(loose)]
    audits.setdefault('deck', PageAudit(page='deck', role='deck')).findings.append(Finding(
        code='font-os-default',
        severity='info',
        page='deck',
        message='这套册子的字体是系统自带族（' + '、'.join(parts)
                + f'）——共 {len(by_role) + len(loose)} 处。字是册子的第二张脸，'
                  '用默认族等于借用所有人的脸',
        fix='字体是你的决定，工具不替你选。这条只是让你知道你拿的是架子上的那一副；'
            '如果这就是你的决定，忽略它',
        evidence={'roles': by_role, 'layerFamilies': sorted(loose),
                  'defaultCount': len(by_role) + len(loose),
                  'knownDefaults': len(_OS_DEFAULT_FAMILIES)},
    ))


_TYPE_SPAN_TARGET = 20.0


_PLACEHOLDER_PATTERNS = (
    # `[NAME]`, `[PHONE]`, `[TODO_ITEM]` — an unfilled slot in square brackets
    (re.compile(r'\[[A-Z][A-Z0-9_ ]{1,20}\]'), '方括号占位'),
    # `{{client}}` — the other common template slot
    (re.compile(r'\{\{[^}\n]{1,40}\}\}'), '双层花括号占位'),
    (re.compile(r'\b(?:TBD|TODO|FIXME)\b'), '未完成标记'),
    (re.compile(r'lorem ipsum', re.IGNORECASE), '假文'),
    (re.compile(r'待填|待补|此处填写|此处置入|占位符'), '中文占位'),
    (re.compile(r'X{3,}'), 'XXX 占位'),
)


def _check_placeholder(spec: Spec, audits: dict[str, PageAudit]) -> None:
    """A template slot that reached the file is not a style problem, it is an unfinished one.

    **The deck that asked for this.** A photo-driven deck shipped with
    `样板申请 · [NAME] | [PHONE] | [EMAIL]` printed across its closing page, and every
    criterion was silent: the text was legible, contrast was fine, nothing overflowed. The
    audit measured what was *there* and had no way to say "but this is a form nobody filled
    in".

    **Why `blocker` and not a reading.** The 38 constraints cover two things — a page that
    lies and a page nobody can read. An unfilled slot is a third: a page that is not
    finished. It costs the author nothing in nerve to fix (there is no design decision in
    "put the client's name here"), and it is the one defect a reader is guaranteed to notice
    first. A deliverable carrying `[NAME]` is not shippable, which is exactly what `blocker`
    means here.

    **The patterns are deliberately narrow.** Square brackets must contain an ASCII capital
    word; `[注]`, `[3]` and `［注］` are not flagged. The Japanese/Chinese bracket is not
    flagged either — it is punctuation in prose far more often than it is a slot.
    """
    hits: list[tuple[str, str, str]] = []
    for page in spec.pages:
        for element in page.elements:
            if element.kind not in ('text', 'number') or element.decorative:
                continue
            text = element.raw.get('text')
            if not isinstance(text, str) or not text:
                continue
            for pattern, _label in _PLACEHOLDER_PATTERNS:
                found = pattern.findall(text)
                if found:
                    # Every token in the layer, not just the first: a contact line is one
                    # layer holding `[NAME] | [PHONE] | [EMAIL]`, and naming only the first
                    # hides two thirds of what has to be replaced.
                    for token in found:
                        hits.append((page.label(), element.name or element.kind, str(token)))
                    break
    if not hits:
        return
    pages = sorted({page for page, _, _ in hits})
    shown = '、'.join(f'{name}「{token}」' for _, name, token in hits[:4])
    for page in pages:
        entry = audits.get(page)
        if entry is None:
            continue
        mine = [(name, token) for label, name, token in hits if label == page]
        entry.findings.append(Finding(
            code='placeholder-text',
            severity='blocker',
            page=page,
            message='未填的占位符印在页面上：'
                    + '、'.join(f'{name}「{token}」' for name, token in mine[:4])
                    + ' —— 这不是不好看，是这份文件还没写完',
            fix='换成真值（客户名、电话、邮箱、真实数字），或整行删掉。'
                '不要让占位符跟着成品出去',
            evidence={'hits': [{'layer': name, 'token': token} for name, token in mine],
                      'pages': pages, 'total': len(hits), 'first': shown},
        ))


# ── 字体装没装 ≠ 这个字有没有 ───────────────────────────────────────────────
#
# `_check_font_is_default` asks whether the family came off the shelf. It cannot see that
# the family has no glyph for a character the page actually uses. 实验4 assigned U+3000
# (IDEOGRAPHIC SPACE) to `Teko SemiBold` — a Latin/Devanagari face whose cmap has no U+3000
# and no CJK at all — and the render printed nine hollow boxes. Nothing reported it: that
# deck was `needs-work` for five `rule-crosses-text` blockers while a character that does
# not exist in its font sat inside the headline.
#
# **Severity is `major`, not `blocker`, and the reason is honest.** PowerPoint falls back to
# another family for a missing glyph, so the delivered file may draw the character after all
# — but the fallback's advance is not the one the author measured the line with, and the
# tool's own preview shows a box. The author cannot tell which they will get, so this names
# the character, names the family, and lets them decide.

_GLYPH_CACHE: dict[str, set[int] | None] = {}
# Only the two characters the renderer turns into breaks before it ever asks for a glyph.
# **ASCII space is not on this list, and that is the whole point of this check's second
# half.** The first draft assumed "a space always has a glyph" and skipped it — then 实验4's
# p03 drew a hollow box right between `5000` and `个`, because the font that page names,
# `Source Han Serif SC Heavy`, is installed on this machine as a 7 329-codepoint subset with
# **no U+0020 at all**. The pptx was clean: one run, one U+0020, one family. The font was not.
_GLYPH_IGNORE = {'\n', '\t'}

# **Not every missing glyph is equally dangerous, and the three observations behind this
# check disagree in a useful way.** 实验4's U+3000 inside `Teko SemiBold` rendered as a hollow
# box; its 「，」inside the same broken serif rendered correctly, because the renderer fell
# back for punctuation; its U+0020 inside that serif rendered as a box. So the severity
# tracks one thing: a **space** has no fallback worth having — its advance *is* its meaning,
# and when it goes missing the line re-flows and the box shows. Anything else is a warning.
_GLYPH_HARD = {' ', '\u00a0', '\u3000', '\u2007', '\u2009', '\u202f', '\u200a',
               '\u200b'} | {chr(code) for code in range(0x2000, 0x200c)}


def _family_codepoints(family: str) -> set[int] | None:
    """Every codepoint the real font file covers, or None if it cannot be read."""
    if family in _GLYPH_CACHE:
        return _GLYPH_CACHE[family]
    covered: set[int] | None = None
    try:
        from fontTools.ttLib import TTFont

        from . import font_table
        path = font_table.path_for(family)
        if path:
            face = TTFont(str(path), lazy=True)
            covered = set()
            for table in face['cmap'].tables:
                covered |= set(table.cmap)
            face.close()
    except Exception:
        covered = None
    _GLYPH_CACHE[family] = covered
    return covered


def _glyph_pieces(element: Element) -> list[tuple[str, str]]:
    """(family, text) pairs for a layer, split the way the renderer splits it."""
    base = element.raw.get('font')
    pieces: list[tuple[str, str]] = []
    text = element.raw.get('text')
    if isinstance(text, str) and text:
        pieces.append((str(base or ''), text))
    for paragraph in element.raw.get('runs') or []:
        runs = paragraph if isinstance(paragraph, list) else [paragraph]
        for run in runs:
            if not isinstance(run, dict):
                continue
            body = str(run.get('text') or '')
            if body:
                pieces.append((str(run.get('font') or base or ''), body))
    return pieces


_GLYPH_NAMES = {' ': '空格', '\u00a0': '不换行空格', '\u3000': '全角空格',
                '\u2009': '窄空格', '\u2007': '数字空格', '\u202f': '窄不换行空格'}


def _glyph_label(char: str) -> str:
    """A space has no shape to print, so name it instead of quoting it."""
    name = _GLYPH_NAMES.get(char)
    if name:
        return f'{name}(U+{ord(char):04X})'
    return f'「{char}」(U+{ord(char):04X})'


def _check_glyph_coverage(spec: Spec, audits: dict[str, PageAudit]) -> None:
    """Does every character a page sets exist in the family it is set in?"""
    dna = spec.dna
    missing: dict[tuple[str, str], list[str]] = {}
    for page in spec.pages:
        for element in page.elements:
            if element.kind not in ('text', 'number') or element.decorative:
                continue
            for raw_family, body in _glyph_pieces(element):
                if not raw_family:
                    continue
                family = dna.font(raw_family) if raw_family in dna.fonts else raw_family
                covered = _family_codepoints(family)
                if covered is None:
                    continue
                for char in body:
                    if char in _GLYPH_IGNORE or ord(char) in covered:
                        continue
                    bucket = missing.setdefault((page.label(), family), [])
                    if char not in bucket:
                        bucket.append(char)
    for (page, family), chars in sorted(missing.items()):
        entry = audits.get(page)
        if entry is None:
            continue
        shown = '、'.join(_glyph_label(char) for char in chars[:3])
        more = f' 等 {len(chars)} 个字符' if len(chars) > 3 else ''
        hard = [char for char in chars if char in _GLYPH_HARD]
        if hard:
            message = (f'{family} 的字表里没有 '
                       f'{"、".join(_glyph_label(c) for c in hard[:3])}——'
                       f'它没有可用的回退，会直接画成方框，整行宽度也跟着变')
        else:
            message = (f'{family} 的字表里没有 {shown}{more}——靠回退能画出来，'
                       f'但回退的宽度不是你量这一行时用的那个')
        entry.findings.append(Finding(
            code='glyph-missing',
            severity='major' if hard else 'minor',
            page=page,
            message=message,
            fix='把这个字符换成该族真有的等宽字符，或把这一段换成一个含中日韩字形的族。'
                '（回退能兜住的字符优先级低，但"能不能兜住"由渲染器决定，不由你决定）',
            evidence={'family': family, 'chars': [f'U+{ord(c):04X}' for c in chars[:8]],
                      'space_like': [f'U+{ord(c):04X}' for c in hard]},
        ))


def _check_type_span(spec: Spec, audits: dict[str, PageAudit]) -> None:
    """Does any page in this deck let a small thing be really small?

    **The measurement that asked for this, and why it is a deck reading.** Three decks, the
    largest type-to-type ratio on any single page of each:

        7-page hand-made sample    30.0x  (300pt numeral over a 10pt label)   1/7 pages >=20x
        12-page deck from it       27.1x  (380pt over 14pt)                   1/12
        11-page closed-room deck   12.5x  (200pt over 16pt)                   0/11

    The closed-room deck is not timid -- every page has a load-bearing move, `boldPages`
    11/11, and `repeated-gesture` is silent. It is *uniformly* bold: 3.5x to 12.5x on every
    page, never one page that drops a footnote to 10pt against a 200pt headline. That reads
    as a very considered document, not as a poster.

    **Why the threshold is per deck and not per page.** Six of the seven hand-made pages sit
    at 4-7x. A per-page rule would have called them wrong, and the rule would have been
    wrong, not the pages. What the sample does is have *one* page that goes all the way.

    `info`, not a defect: this measures nerve, and the audit does not charge for nerve.
    """
    spans: list[tuple[str, float, float, float]] = []
    for page in spec.pages:
        entry = audits.get(page.label())
        if entry is None:
            continue
        sizes = [float(s) for s in (entry.metrics.get('typeSizes') or []) if s]
        if len(sizes) < 2 or min(sizes) <= 0:
            continue
        spans.append((page.label(), max(sizes) / min(sizes), max(sizes), min(sizes)))
    if not spans:
        return
    best = max(spans, key=lambda item: item[1])
    if best[1] >= _TYPE_SPAN_TARGET:
        return
    audits.setdefault('deck', PageAudit(page='deck', role='deck')).findings.append(Finding(
        code='type-span-thin',
        severity='info',
        page='deck',
        message=(f'全册最大的字号跨度 {best[1]:.1f}×（{best[0]}：'
                 f'{best[2]:.0f}pt ÷ {best[3]:.0f}pt）'),
        # **不判决。** 原来 message 的后半句是「没有一页让一小段字真的小下去，整本读起来
        # 是文档，不是海报」——那是判决，而且和 `boldPages` 那条一样，同一句话对不同体裁
        # 恰好相反：一本 32 页的技术说明书把脚注压到 8pt 是排版事故，不是胆量。手册第 9 条
        # 铁律说「读数会骗人」，那这条读数就不该自带结论。数字、位置、以及怎么做大跨度，
        # 三样都在这里；要不要做，作者判断。
        fix='想让跨度变大，加小不加大的那一路更省：脚注/出处/单位降到 10pt 左右，'
            '跨度立刻翻倍，页面反而更干净（标题已经够大时再放只是堆字）。'
            '但这只是可选做法——技术文档、合同附件这类体裁把跨度压在 10× 上下是对的',
        evidence={'deckMax': round(best[1], 2), 'page': best[0],
                  'largest': best[2], 'smallest': best[3],
                  'target': _TYPE_SPAN_TARGET,
                  'perPage': [{'page': p, 'span': round(s, 2)} for p, s, _, _ in spans]},
    ))


def _check_dna_overridden(spec: Spec, audits: dict[str, PageAudit]) -> None:
    """The author declared these DNA keys and the engine replaced them. Say so.

    **This is an info, and it is the most important info in the audit.** `identity.dna_of`
    lets the derived voice win every semantic slot on purpose — it exists because nine decks
    kept drifting back to hand-written palettes, and a voice that yields to whatever the
    author typed is not an identity. That direction is right.

    What was missing is the sentence afterwards. A spec that writes `dna.fonts: {body:
    MiSans}` and no `voiceAuto: false` loads with `Source Han Sans SC / Microsoft YaHei`,
    and then two criteria fire at once: `font-not-installed` ("Source Han Sans SC cannot be
    drawn") and `font-not-in-dna` ("MiSans is foreign"). Both true, both about the engine's
    own substitution, and both pointing the author away from the fix. Measured on a
    one-page spec whose title was `一份…`: blocker for a font nobody asked for, minor for the
    font they did ask for.

    Reporting the override first turns a contradiction into a sequence: *your `fonts` was
    replaced by the voice derived from your title; write `voiceAuto: false` to keep it.*
    """
    overridden = getattr(spec, 'dna_overridden', None) or {}
    substituted = getattr(spec, 'font_substituted', None) or {}
    if not overridden and not substituted:
        return
    names = sorted(overridden)
    # **The engine's own substitution gets named here, not blamed on the author.**
    #
    # A voice may ask for `Source Han Sans SC`; on a machine without it the deck used to
    # inherit that family and collect a `font-not-installed` blocker — against an author who
    # never wrote the name. `identity._usable_fonts` now swaps in the nearest installed face
    # and records `{role: {asked, used}}`; this is where the author gets told.
    if substituted:
        swaps = '、'.join(f'{role} {item["asked"]} → {item["used"]}'
                          for role, item in sorted(substituted.items()))
        tail = f'；另外 identity 的字体里有本机装不上的，已就近替换：{swaps}'
    else:
        tail = ''
    message = (f'deck.dna 里的 {("、".join(names))} 被引擎按标题推导的 identity 覆盖了：'
               f'作者写下的值没有生效' if names else '字体被按标题推导的 identity 决定，'
               '其中有本机装不上的族')
    audits.setdefault('deck', PageAudit(page='deck', role='deck')).findings.append(Finding(
        code='dna-overridden',
        severity='info',
        page='deck',
        message=message + tail,
        fix='要保留自己写的 palette / fonts / background，在 deck.dna 里加 "voiceAuto": false；'
            '只想改个别颜色或字体就写 paletteOverrides / fontOverrides，它们是覆盖出口',
        evidence={'overridden': names,
                  'declared': {key: overridden[key] for key in names},
                  'fontSubstituted': substituted,
                  'voice': str(getattr(spec.dna, 'voice', '') or '')},
    ))


def _check_colour_repaired(spec: Spec, audits: dict[str, PageAudit]) -> None:
    """The legibility pass repainted type the author coloured. Say which, to what, and why.

    **This criterion exists because a silent repair and a bug look identical from outside.**

    `scene.resolve_spec_palette` has one job it should keep: type the reader cannot see is
    not a colour decision. Its direction is right and this check does not second-guess it —
    it never asks the pass to stop, and it is an `info`, never a veto.

    What was missing is the sentence afterwards, and that collided with a rule this engine
    holds elsewhere: a colour the author measured is authoritative. Measured on a 12-page
    deck (社区治理, 2026-12-03): five cover layers declared a light `onDeep` over a
    photographed dark ground, none carried `onFill`, so the pass read the deck's `paper`
    (light) as their surface, computed 1.6:1 and repainted all five near-black. The cover
    rendered with its title invisible against the photograph — **and the report said
    `pass`.** The author's fix was to declare `onFill` with the ground the type really sits
    on; nothing in the report pointed at it, and that fix is only discoverable by reading
    `scene.py`.

    The fix text names `onFill` because that is the actual remedy, and the one thing the
    author could not have guessed. It deliberately does *not* recommend a different colour:
    choosing the colour is the author's job, and the pass is already reporting its own
    reading here.

    Reported per deck, not per layer: twelve rows of the same cause is a wall, and the rows
    are in `evidence` for anyone who wants them.
    """
    repaired = getattr(spec, 'colour_repaired', None) or []
    if not repaired:
        return

    # One row per distinct (page, element, field): a repair can be attempted twice on the
    # same layer by the two branches above, and the second is not news.
    seen: dict[tuple, dict] = {}
    for row in repaired:
        key = (row.get('page'), row.get('element'), row.get('field'))
        seen.setdefault(key, row)
    rows = sorted(seen.values(), key=lambda row: (str(row.get('page')), str(row.get('element'))))

    pages = sorted({str(row.get('page')) for row in rows})
    named = '、'.join(pages[:4]) + ('…' if len(pages) > 4 else '')
    detail = '；'.join(
        f'{row["element"]} {row["from"]} → {row["to"]}'
        f'（压 {row["surface"]}，{row["ratio"]:g}:1 < {row["floor"]:g}:1）'
        for row in rows[:3]
    )
    more = f'，另有 {len(rows) - 3} 处' if len(rows) > 3 else ''
    first = rows[0]

    message = (
        f'引擎改了作者写的颜色：{len(rows)} 处，涉及 {named}。'
        f'例如 {detail}{more}。'
        f'原因：这些文字层没有说明自己压在什么颜色上，引擎按页底色去量，'
        f'判成「几乎看不见」（{first["ratio"]:g}:1），于是调到了可读。'
        f'**这个修复本身是对的，但页面上你会看到自己写的颜色不见了，而改前改后都不是你选的。**'
    )
    audits.setdefault('deck', PageAudit(page='deck', role='deck')).findings.append(Finding(
        code='colour-repaired',
        severity='info',
        page='deck',
        message=message,
        fix='给这层文字加 "onFill": "<它真正压着的颜色>"，引擎就会按真实底色去量'
            '（照片、色块、深底上的浅字都属这一类），你写的颜色原样保留；'
            '如果你要的本来就是引擎调出来的那个颜色，什么都不用做',
        evidence={'count': len(rows),
                  'pages': pages,
                  'repaired': rows},
    ))


def _check_register_floor(spec: Spec, audits: dict[str, PageAudit]) -> None:
    """A layer that declares a register and then sits below that register's floor.

    **The floor is skipped for declared registers on purpose.** `typography.snap_voice`
    honours a declared `note`/`prose` because the author measured the box at that size, and
    raising it would re-wrap lines the author wrote — that was 111 false `text-collision`
    blockers in one round. The cost of that decision is a one-key bypass: `prose` at 9px is
    kept at 9 (`probe28`: `note, 8px → kept 8`, one `type-too-small` minor). A model that
    wants to dodge every size rule writes a register and is done.

    So the floor does not come back, but **the exception becomes visible**: declaring a
    register below its own floor is a disclosure, not a pass. `prose` under 16 and `note`
    under 14 are the two floors in `voice.FLOOR_PX`; the reported numbers come from there,
    not from a copy that can drift.
    """
    from .voice import FLOOR_PX

    for page in spec.pages:
        offenders = []
        for element in page.elements:
            if element.kind not in ('text', 'number'):
                continue
            register = str(element.raw.get('voiceRegister') or '').strip().lower()
            floor = FLOOR_PX.get(register)
            if not floor:
                continue
            try:
                size = float(element.raw.get('size') or 0.0)
            except (TypeError, ValueError):
                continue
            if size <= 0 or size >= floor - 0.01:
                continue
            offenders.append((element.label(), size, register, floor))
        if not offenders:
            continue
        entry = audits.get(page.label())
        if entry is None:
            continue
        # **One line per page, not one per layer.** A furniture-heavy page declares `note`
        # on its eyebrow, sub, captions, source and folio, all at 10–13px — the sample deck
        # raised 79 of these individually, which turns a disclosure into wallpaper. The
        # question is "did this page opt out of the floor", and one answer serves it.
        smallest = min(offenders, key=lambda item: item[1])
        entry.findings.append(Finding(
            code='register-below-floor',
            severity='info',
            page=page.label(),
            message=f'{len(offenders)} 个图层声明了登记册却低于其下限'
                    f'（最小 {smallest[1]:g}px，{smallest[2]} 的下限是 {smallest[3]:g}px）：'
                    f'字号下限对它们不生效',
            fix='声明 voiceRegister 等于说"我按这个字号量过盒子"，所以下限让路。'
                '要么把字号提到下限，要么确认这真的是量过的家具层（眉标/页脚/来源）'
                '——别用它一次性关掉字号规则',
            evidence={'layers': [item[0] for item in offenders],
                      'smallest': {'layer': smallest[0], 'size': smallest[1],
                                   'register': smallest[2], 'floor': smallest[3]}},
        ))


def _check_dna(spec: Spec, audits: dict[str, PageAudit], rendered_pages: dict) -> None:
    """Is every family the deck *draws* declared in its Visual DNA?

    **The question is about families, and the criterion used to read role names.**

    A text layer's `font` key carries whatever the caller passed as `role`, and the engine has
    two kinds of those: the role names the DNA keys (`display`/`body`/`mono`/…) and the
    register names `figrender` and `textlayout` use as *roles* (`subheading`, `caption`, …).
    `Dna.font()` resolves the second kind to `body` — that is deliberate and it is why the
    page renders correctly — but `_check_dna` compared the raw string against `dna.fonts`, so
    a figure event name emitted with `role='subheading'` was reported as "a font that is not
    in the DNA".

    Four of eight decks reported this finding on `subheading`, and two of them worked around
    it by adding `subheading: <a real family>` to `deck.dna.fonts` — **authors treating a
    census defect as a page defect**, which is what a gate must never make them do. The
    finding's own `fix` ("register them in deck.dna.fonts, or use a registered role name")
    confirms the criterion believed it was talking about families.

    So the comparison is against the **resolved** family: `dna.font(role)` is the family the
    renderer will actually use, and that is the thing a DNA either declares or does not. A
    genuinely foreign family — an element that names `Arial` on a DNA of HarmonyOS — still
    reports, because `dna.font('Arial')` falls back to `body` only when the *role* is unknown,
    and a concrete family name is compared to the declared set directly.
    """
    dna = spec.dna
    families = Counter()
    for page in spec.pages:
        for element in page.elements:
            raw_family = element.raw.get('font')
            if element.kind == 'text' and raw_family:
                families[str(raw_family)] += 1
    # A font is "in the DNA" if it is one of the declared families, a declared role name, a
    # role the DNA resolves (see the docstring), or a family installed on this machine.
    declared = {str(value) for value in dna.fonts.values() if value}
    unknown = []
    for name in families:
        if name in dna.fonts or name in declared or os.path.exists(name):
            continue
        resolved = dna.font(name)
        # A role the DNA resolves to a declared family is not drift: the renderer uses that
        # family and the DNA is the thing that said so.
        if name in ROLE_NAMES and resolved in declared:
            continue
        unknown.append(name)
    if unknown:
        finding = Finding(
            code='font-not-in-dna', severity='minor', page='deck',
            message=f'以下字体不在 Visual DNA 字体体系中：{", ".join(sorted(unknown)[:4])}',
            fix='把它们登记到 deck.dna.fonts，或改用已登记的角色名（display/body/serif/mono）',
            evidence={'unknown': sorted(unknown),
                      'declared': sorted(declared_roles(dna))},
        )
        audits.setdefault('deck', PageAudit(page='deck', role='deck')).findings.append(finding)


# The role names the engine passes to `text_layer` as `font`. They are *roles*, not families:
# `Dna.font(role)` resolves each to a declared family, and a DNA that declares the family the
# role resolves to has declared it. Kept here rather than inferred, so the criterion and the
# emitter cannot drift — `scripts/_r19_probe_fontroles.py` prints the census this list came
# from, and `_r19_selfcheck` S11 asserts every name here is one `family_for` resolves.
ROLE_NAMES = ('display', 'headline', 'subheading', 'body', 'data', 'label', 'mono',
              'serif', 'caption', 'footnote', 'deck', 'prose', 'note')


def declared_roles(dna) -> set:
    """The role names a DNA declares, for the finding's evidence."""
    return {str(name) for name in (dna.fonts or {})}


def _check_repetition(spec: Spec, audits: dict[str, PageAudit]) -> None:
    signatures = [(page.label(), page.role,
                   next((a.metrics.get('signature') for a in [audits.get(page.label())] if a), ''))
                  for page in spec.pages]
    counts = Counter(sig for _, _, sig in signatures if sig)
    for signature, count in counts.items():
        if count >= 2 and signature:
            pages = [label for label, _, sig in signatures if sig == signature]
            finding = Finding(
                code='repeated-layout', severity='major', page=', '.join(pages[:4]),
                message=f'{len(pages)} 页使用了几乎相同的元素分布结构：{pages}',
                fix='改变其中至少一页的构图逻辑（换轴、换比例、换焦点位置），而不是微调坐标',
                evidence={'pages': pages, 'signature': signature},
            )
            for label in pages[1:3]:
                if label in audits:
                    audits[label].findings.append(finding)

    roles = [page.role for page in spec.pages]
    if roles.count('statement') >= 3:
        finding = Finding(
            code='role-monotony', severity='minor', page='deck',
            message=f'有 {roles.count("statement")} 页都是 statement 角色，节奏单一',
            fix='在中间插入 data / gallery / minimal / quote 页，形成视觉节奏起伏',
        )
        audits.setdefault('deck', PageAudit(page='deck', role='deck')).findings.append(finding)


_GESTURE_LEAD = 0.20      # type size ÷ canvas height that counts as "the page's big thing"
_GESTURE_MIN = 3          # how many pages must share a gesture before it is a formula


def _check_repeated_gesture(spec: Spec, audits: dict[str, PageAudit]) -> None:
    """The same *move* three times, which `repeated-layout` cannot see.

    **`repeated-layout` compares whole-page fingerprints, and a fingerprint is all-or-
    nothing.** `layout._signature` maps every element to a 1/6 × 1/4 cell and a size class;
    two pages collide only if *every* element lands in the same cells. That catches a page
    copied wholesale and nothing else.

    Measured on a deck written from the skill alone: three pages each put one enormous
    numeral on one side and the content on the other — `412` left, `4` left, `1` right. Same
    move three times, three different roles, three completely different fingerprints, zero
    findings. The `role-monotony` check saw "three statement pages" and said the colours were
    monotonous; the actual defect was that the author found one strong idea and stopped
    looking.

    So the gesture is deliberately coarse: **a text layer at least a fifth of the frame tall
    is doing the work**, wherever it sits. Position and size class are *not* part of the
    signature — a giant numeral on the left and a giant numeral on the right are the same
    answer to the same question, and that is the thing worth naming.

    It is an `info`, not a defect. Three big numerals is a legitimate answer for a deck about
    three numbers; the finding exists so the author hears the repetition from the tool
    rather than from a reader. **Not "don't use big type" — "don't let it be the default
    answer".**
    """
    from .common import CANVAS_W, CANVAS_H

    gestures: dict[str, list[str]] = {}
    for page in spec.pages:
        best = 0.0
        for element in page.elements:
            if element.kind not in ('text', 'number'):
                continue
            try:
                size = float(element.raw.get('size') or 0.0)
            except (TypeError, ValueError):
                continue
            best = max(best, size)
        if best / CANVAS_H >= _GESTURE_LEAD:
            gestures.setdefault('big-type', []).append(page.label())
        # **The share is what is on screen, not what the box declares.** A bleed image is
        # routinely authored taller than the frame (p07 of the photo deck is 430x720 in a
        # 1280x720 canvas but declared 430x1020, with 300px running off the bottom). Using
        # the declared box counted that page as 47.6% and made the report say three pages
        # share the gesture, when the visible strip is 33.6% and only two pages actually do.
        for element in page.elements:
            if element.kind != 'image' or element.decorative:
                continue
            clipped_w = max(0.0, min(element.x + element.w, CANVAS_W) - max(element.x, 0.0))
            clipped_h = max(0.0, min(element.y + element.h, CANVAS_H) - max(element.y, 0.0))
            if clipped_w * clipped_h > CANVAS_W * CANVAS_H * 0.45:
                gestures.setdefault('full-bleed-image', []).append(page.label())
                break

    if not gestures:
        return
    deck_entry = audits.setdefault('deck', PageAudit(page='deck', role='deck'))
    described = {'big-type': '一个大字作承重物',
                 'full-bleed-image': '一张满幅图作承重物'}
    for name, pages in sorted(gestures.items()):
        if len(pages) < _GESTURE_MIN:
            continue
        deck_entry.findings.append(Finding(
            code='repeated-gesture',
            severity='info',
            page='deck',
            message=f'{len(pages)} 页都用{described.get(name, name)}'
                    f'（{", ".join(pages[:6])}{"…" if len(pages) > 6 else ""}）'
                    f'——同一个手势用了 {len(pages)} 次，读者看到的是套式',
            fix='工具量到的是频率，不是错：本册找到一个能承重的手法之后，没再找第二个。'
                '要问的是内容本身——这几页讲的如果确实是同一个量，同一手势是诚实的；'
                '如果它们讲的是不同的事，那这个手势已经不承载它了',
            evidence={'gesture': name, 'pages': pages, 'leadThreshold': _GESTURE_LEAD},
        ))


def _check_repeated_slot(spec: Spec, audits: dict[str, PageAudit]) -> None:
    """同一档字号落在同一个位置，连续三页以上——`repeated-gesture` 看不见的那种套式。

    **为什么另立一条，而不是把 `repeated-gesture` 的阈值调低。** 那一条的签名是
    "字大到占住画幅的 20% 以上"（144px），它回答的是"这本书有没有第二个能承重的手法"。
    实测的这本 12 页册子，最大字号只有 72–92px，一条都到不了阈值；可第 2 到第 6 页
    是**连续五页、同一档 72px、同一个左上角（66, 82 / 92 / 84 / 78 / 74）**——
    缩略图上那五页长得一模一样，而工具一句话都没说。

    **调低阈值是错的解法。** 大字占半页是"一个强烈的手法用了三次"；72px 标题排在同一
    处是"一个弱的手法用了五次"。两者的病不同，修法也不同：前者要多找一个手法，后者
    只是没换过开头。一条判据同时管两件事，它给出的建议必然是错的（R12 那次收窄已经
    撞过这个墙）。

    **所以这里量的是位置与档位的关系，不是字号绝对大小。** 三个条件同时成立才算：

    1. 同一档字号（相差 10% 以内）；
    2. 落在同一个位置（x、y 都在 24px 以内）；
    3. 连续三页以上（不是"全册任意三页"——重复要连着才伤节奏）。

    第 3 条是这条判据的关键，也是它敢报出来的理由：**重复本身不错，连着的重复才让读者
    觉得这一页和上一页没区别**。第七页重新开一个头是节奏，二到六页一样就是套式。

    **它不报"该换成什么"。** 换左对齐、换通栏、换图文对半——每一条都是递答案。它只把
    "连续五页开头一样"这件事说出来，因为那是读者会立刻看见、而作者写过五遍之后看不见的。
    """
    from .common import CANVAS_H

    # 连续页里"最大那层"的位置与档位。
    columns: list[tuple[str, float, float, float]] = []
    for page in spec.pages:
        best = None
        for element in page.elements:
            if element.kind not in ('text', 'number'):
                continue
            try:
                size = float(element.raw.get('size') or 0.0)
            except (TypeError, ValueError):
                continue
            if best is None or size > best[0]:
                best = (size, element.x, element.y)
        if best is None:
            continue
        columns.append((page.label(), best[0], best[1], best[2]))

    if len(columns) < _SLOT_MIN_RUN:
        return

    def same_slot(a, b) -> bool:
        if abs(b[1] - a[1]) > a[1] * _SLOT_SIZE_TOLERANCE:
            return False
        return abs(b[2] - a[2]) <= _SLOT_POSITION_PX and abs(b[3] - a[3]) <= _SLOT_POSITION_PX

    # 找最长的一段连续同槽。
    runs: list[list[tuple]] = []
    current = [columns[0]]
    for row in columns[1:]:
        if same_slot(current[-1], row):
            current.append(row)
        else:
            runs.append(current)
            current = [row]
    runs.append(current)

    longest = max(runs, key=len)
    if len(longest) < _SLOT_MIN_RUN:
        return

    size = longest[0][1]
    x, y = longest[0][2], longest[0][3]
    deck_entry = audits.setdefault('deck', PageAudit(page='deck', role='deck'))
    deck_entry.findings.append(Finding(
        code='repeated-slot',
        severity='info',
        page='deck',
        message=(f'连续 {len(longest)} 页的标题落在同一处：{size:g}px、'
                 f'左上角 ({x:g}, {y:g})——{", ".join(r[0] for r in longest)}。'
                 f'**连着的重复读起来不是统一，是这一页和上一页没换过开头。**'),
        fix=('这不是字号问题，是开头没变过。工具只量到位置和档位相同，'
             '答不了这几页该不该一样——那要看它们讲的是不是同一件事：'
             '如果这五页确实在推进同一件事，同一个开头是诚实的分章；'
             '如果它们是五个不同的发现，读者看不出区别是因为你没告诉他们区别在哪'),
        evidence={'pages': [r[0] for r in longest], 'size': size,
                  'x': x, 'y': y, 'runLength': len(longest)},
    ))


_SLOT_MIN_RUN = 3             # 连续几页同槽算套式
_SLOT_SIZE_TOLERANCE = 0.10   # 同档：10% 以内
_SLOT_POSITION_PX = 24.0      # 同位置：24px 以内


def _check_consistency(spec: Spec, audits: dict[str, PageAudit]) -> None:
    # `uniform-density` used to sit here. It compared the per-page `coverage` metric,
    # which is 1.0 on every page (every page has a full-canvas ground), so the spread
    # was always 0.0% and the finding fired on every deck: a reading that can only say
    # one thing is not a reading. Density differences are visible in `force` per page.

    type_families = Counter()
    for page in spec.pages:
        family = str(page.raw.get('typeFamily') or '')
        if family:
            type_families[family] += 1
    if len(type_families) > 2:
        finding = Finding(
            code='inconsistent-type-system', severity='minor', page='deck',
            message='页面声明了多套字体族，跨页字体语言不统一',
            fix='整套只保留 1 套主字体 + 1 套辅助字体',
        )
        audits.setdefault('deck', PageAudit(page='deck', role='deck')).findings.append(finding)

    # A deck may legitimately use many sizes (a 160px cover title and an 11px
    # imprint both belong, and display sizes appear once per page by nature), so
    # what matters is whether the *body* sizes form a reusable scale. Body text
    # that invents a new size every time is one-off noise dressed as hierarchy.
    sizes_all: list[float] = []
    for audit in audits.values():
        if audit.page == 'deck':
            continue
        sizes_all.extend(audit.metrics.get('typeSizes') or [])
    if sizes_all:
        # Only true body/annotation sizes must reuse a step. Above ~26px an
        # element is a page headline, and headlines are one-per-page by nature.
        body = [size for size in sizes_all if size <= 26]
        counts = Counter(round(size) for size in body)
        singles = sorted(size for size, count in counts.items() if count == 1)
        if len(singles) >= 4 and len(singles) / max(1, len(counts)) > 0.45:
            finding = Finding(
                code='type-scale-drift', severity='minor', page='deck',
                message=f'正文层级里有 {len(singles)} 个只用了一次的字号，阶梯被一次性数值打散',
                fix='从 deck.dna.type_scale 里取字号，让同一层级的文字复用同一个值',
                evidence={'oneOff': singles},
            )
            audits.setdefault('deck', PageAudit(page='deck', role='deck')).findings.append(finding)


_PITCH_MIN_CELLS = 4     # three is a list; four in a row with even gaps is a rhythm
_PITCH_TOLERANCE = 8.0   # px a gap may wander before the row stops being regular


def _is_ordinal(token: str) -> bool:
    """Is this cell a member of an ordered series — ①, II., 3., D, step 4?

    A run of markers on one baseline is not a card row even when every gap is identical,
    because the reader is not counting the gaps: the numbering says "these follow each
    other", and that claim is carried by the glyph, not by an axis. 台账 p10 draws seven
    numbered steps across the frame with no rule anywhere and is a process diagram; before
    this function it was reported as "读起来像一排卡片".
    """
    text = (token or '').strip()
    if not text or len(text) > 6:
        return False
    if any('\u2460' <= ch <= '\u2473' or '\u2488' <= ch <= '\u249b' for ch in text):
        return True                                   # ①..⑳ and ⒈..⒛
    if re.fullmatch(r'[(（]?\d{1,2}[)）.、:：]', text):
        return True                                   # 1  1.  2)  （3）
    if re.fullmatch(r'[IVXLCDM]{1,5}[.、]?', text):
        return True                                   # I  IV  VII
    if re.fullmatch(r'[A-Za-z][.)]', text):
        return True                                   # a.  B)
    return False


def _column_stack(page, row: list) -> int:
    """How many elements sit directly under this row's cells, aligned to columns.

    A table is not a card row, and the difference is not the horizontal rhythm — a 9x5
    matrix has perfectly even column pitch. The difference is that the row is the **header**
    of a grid: every cell has neighbours below it on the same x. 台账 p05 has 21 texts on
    one x and only 6 on one y; it was reported as a card row because this check only ever
    looked rightwards along the baseline, never down.

    Returns the number of distinct columns that carry at least two stacked elements.
    """
    tolerance = 6.0
    columns: dict[int, int] = {}
    for anchor in row:
        column = 0
        for element in page.elements:
            if element is anchor or element.kind != 'text' or element.decorative:
                continue
            if abs(element.x - anchor.x) > tolerance:
                continue
            # Only things *below* count: a caption above the row is a title, not a table.
            if element.y <= anchor.y + 4:
                continue
            column += 1
        if column:
            columns[round(anchor.x / 4)] = column
    return len(columns)


def _pitch_row(texts: list) -> dict | None:
    """≥4 non-decorative text cells on one baseline with even gaps, or None.

    Returns `{count, pitch, band, labels}`. `band` is the vertical span the row occupies,
    which `_scale_context` then tests against the page.
    """
    cells = []
    for element in texts:
        try:
            size = float(element.raw.get('size') or 0.0)
        except (TypeError, ValueError):
            continue
        if size >= 12:
            cells.append(element)
    if len(cells) < _PITCH_MIN_CELLS:
        return None
    # Group by baseline; a row is one baseline, so the widest such group is the candidate.
    groups: dict[int, list] = {}
    for element in cells:
        groups.setdefault(round(element.cy / 10), []).append(element)
    for _, group in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if len(group) < _PITCH_MIN_CELLS:
            continue
        group.sort(key=lambda el: el.x)
        # The cells must be the same sort of thing: a 90pt numeral next to three 12pt
        # captions is a hierarchy, not a row.
        sizes = [round(float(el.raw.get('size') or 0.0)) for el in group]
        if max(sizes) - min(sizes) > 3:
            continue
        gaps = [b.x - a.x for a, b in zip(group, group[1:])]
        if not gaps or min(gaps) <= 0:
            continue
        mean = sum(gaps) / len(gaps)
        spread = (sum((g - mean) ** 2 for g in gaps) / len(gaps)) ** 0.5
        if spread > _PITCH_TOLERANCE * 0.5 or max(gaps) - min(gaps) > _PITCH_TOLERANCE:
            continue
        # **An ordered series is not a card row**, however even its gaps are. The numbering
        # is the axis: it says these follow each other, and no rule is required to say it.
        if all(_is_ordinal(el.raw.get('text') or '') for el in group):
            continue
        top = min(el.y for el in group)
        bottom = max(el.y + el.h for el in group)
        return {'count': len(group), 'pitch': mean, 'band': (top, bottom),
                'labels': [el.name or el.label() for el in group][:8], 'cells': group}
    return None


# An axis is **visibly thinner than what it explains**. Without this the page background —
# full width, full height, containing every row's midline — satisfied the crossing test, so
# the check could only ever fire on pages that had no background at all.
_AXIS_MAX_THICKNESS = 0.40
# An axis drawn *along the row's bottom edge* rather than through it: the tick-scale case.
# p05 of 实验3 put its rule at y=570 with the ticks ending at y=570 and the row's midline at
# 555 — one pixel outside a `y ± 4` window, so a page that says "每一格 = 1 个批" and draws
# 61 ticks on a 1208px baseline was reported as "等宽卡片并排".
#
# **2026-12-03: 8 was still too tight, and the page that proved it was a histogram.**
# 台账 p06 draws twelve bars on a rule at y=520 and puts its hour labels at y=532 — the axis
# sits 12px above the label band, because that is where a bar chart's baseline goes: the
# bars stand *on* it and the labels hang *below* it. The finding said "这一行上没有横贯的
# 轴" about a page whose whole lower half is one. Read the constant as "how far a drawn axis
# may sit from the row it explains", not as "how sloppy the author was".
_AXIS_EDGE_TOLERANCE = 20.0
# **一条轴可以画在这一行的上方。** 上面那个数守的是"轴压在字脚下"（刻度页），
# 而直方图把轴画在**柱脚**上、把标签挂在**轴的下方**——于是轴比整行文字高一个
# 文字行的高度，而不是低一点点。台账 p06 就是这么画的：轴 y=520、标签带
# 532–551，差 30.8px，超过了容差，于是一页下半部分全是轴被报成"没有轴"。
#
# 判据不是"差多少像素"，而是**它和这一行的关系是什么**：轴如果落在这一行
# 顶边往上 `_AXIS_ABOVE` 与底边往下 `_AXIS_EDGE_TOLERANCE` 之间，它就是这一行的轴。
# 再往上就是"一条画在行上方的带子"，那是页眉装饰，不是轴。
_AXIS_ABOVE = 60.0


def _scale_context(page, band: tuple[float, float]) -> bool:
    """Does anything on this page draw an axis for this row?

    Two placements count, because authors draw axes in two places: **across** the row (a
    rule or band behind the cells) and **along its bottom edge** (a tick scale with the
    baseline underneath). Either one is enough; the point of the test is still to catch the
    row with nothing behind it.

    Two limits this function does *not* overcome, and neither of them is a defect to hide:

    - A **page ground** is not an axis. Excluded by thickness, not by `decorative`, because
      an author who omits the flag is still not drawing an axis.
    - A **unit caption** ("每一格 = 1 个批") *does* establish a scale for a reader, and this
      function cannot see it: it reads geometry, not prose. That is why the message below
      says what was looked for instead of asserting the page explains nothing.
    """
    top, bottom = band
    mid = (top + bottom) / 2
    for element in page.elements:
        if element.kind not in ('rect', 'rule', 'line', 'frame') or element.decorative:
            continue
        if element.w < CANVAS_W * 0.6:
            continue
        if element.h > CANVAS_H * _AXIS_MAX_THICKNESS:
            continue
        if element.y - 4 <= mid <= element.y + element.h + 4:
            return True
        if abs(element.y - bottom) <= _AXIS_EDGE_TOLERANCE:
            return True
        # 轴画在这一行的上方（直方图的柱脚、条形图的底线）：看的是它和这一行的
        # 关系，不是它和某一条边的像素差。
        if -_AXIS_ABOVE <= element.y - top <= _AXIS_EDGE_TOLERANCE:
            return True
    return False


def _boxes_are_a_table(page, row: list) -> int:
    """How many of these boxes are a header of a grid — i.e. have boxes stacked under them.

    The same distinction as `_column_stack`, for the `rect` branch: a row of equal boxes is
    a card row only if nothing continues downward from it. In a matrix every cell sits above
    and below other cells, so the "row" the check found is one row of many.
    """
    tolerance = 8.0
    filled = 0
    for anchor in row:
        below = 0
        for element in page.elements:
            if element is anchor or element.kind not in ('rect', 'frame') or element.decorative:
                continue
            if abs(element.x - anchor.x) > tolerance or abs(element.w - anchor.w) > tolerance:
                continue
            if element.y <= anchor.y + anchor.h - 1:
                continue
            below += 1
        if below:
            filled += 1
    return filled


def _check_templatism(spec: Spec, audits: dict[str, PageAudit]) -> None:
    """Flag the layouts the brief forbids by name, when they actually appear."""
    for page in spec.pages:
        images = [el for el in page.elements if el.kind == 'image' and not el.decorative]
        texts = [el for el in page.elements if el.kind == 'text' and not el.decorative]
        boxes = [el for el in page.elements
                 if el.kind in ('rect', 'frame') and not el.decorative]
        audit = audits.get(page.label())
        if audit is None:
            continue
        if len(images) == 1 and len(texts) >= 2:
            image = images[0]
            # **The split the width gate could not see.** A photo column a third of the frame
            # wide and cutting through the full height is the most common side-by-side there
            # is, and it sat one half of one percent outside a 0.34 width gate: a deck put
            # its photo at 430/1280 = 0.336 and the check stayed silent, while two other pages
            # of the same deck at 0.37 and 0.59 were reported. The width was never the point
            # — a column that runs the full height and leaves the prose beside it is a split
            # whatever its width. So height qualifies on its own, and it is the *visible*
            # height, because a bleed column is routinely authored taller than the frame.
            visible_h = (max(0.0, min(image.y + image.h, CANVAS_H) - max(image.y, 0.0)))
            if (image.w / CANVAS_W > 0.34 and image.h / CANVAS_H > 0.5) \
                    or visible_h / CANVAS_H >= 0.85:
                side_texts = [el for el in texts if el.cx < image.x or el.cx > image.x + image.w]
                if len(side_texts) >= 2 and not _has_overlap(image, side_texts):
                    audit.findings.append(Finding(
                        code='template-side-by-side', severity='info', page=page.label(),
                        message='这一页是典型的「左图右文/右图左文」切割版式',
                        fix='让图文真正融合：让图出血到页边、让文字压在图内负空间、或裁成非常规比例',
                    ))
        # One `template-card-row` per page is enough: an eight-bar row with eight labels
        # under it is one layout, not two, and reporting both inflated `counts.info` while
        # telling the author the same thing twice.
        card_row_reported = False
        if len(boxes) >= 3:
            widths = [round(el.w / 8) for el in boxes]
            heights = [round(el.h / 8) for el in boxes]
            rows = Counter(round(el.y / 8) for el in boxes)
            if len(set(widths)) <= 2 and len(set(heights)) <= 2 and max(rows.values()) >= 3:
                # **This branch never asked whether the row is a scale.** The text branch
                # below has consulted `_scale_context` since it was written; this one looked
                # only at the boxes. So a page that draws a tick scale — 61 identical 2×30
                # rects on one baseline, one per 批 — was reported as "等宽卡片并排的网格版式"
                # while the skill says out loud that equal spacing is the honest drawing of an
                # interval. A criterion that fires on the deliberate use of a scale teaches
                # authors to stop drawing scales, which is worse than not having it.
                row_key = max(rows.items(), key=lambda kv: kv[1])[0]
                row_boxes = [el for el in boxes if round(el.y / 8) == row_key]
                band = (min(el.y for el in row_boxes), max(el.y + el.h for el in row_boxes))
                if not _scale_context(page, band) and _boxes_are_a_table(page, row_boxes) < 2:
                    audit.findings.append(Finding(
                        code='template-card-row', severity='info', page=page.label(),
                        message=f'这一页有 {len(row_boxes)} 个等宽等高的方框排在同一行上，'
                                f'这一行底下没有横贯的轴（基线 / 色带 / 刻度）——'
                                f'它读起来像一排卡片',
                        fix='要么让这一排真的落在一条轴上，让等距成为内容；要么打破均分：'
                            '让其中一个明显更大、更重或更长。'
                            '（若你已经用一句单位说明交代了标度，这条可以不理——'
                            '工具量的是几何，读不到那句话）',
                        evidence={'shape': 'rect-row', 'count': len(row_boxes)},
                    ))
                    card_row_reported = True
        # **The same failure with type instead of boxes, which this check could not see.**
        #
        # A page ran eight equal-pitch numerals across the frame — one per week — and the
        # row above never fired, because those were `text` elements and this branch only
        # looked at `rect`/`frame`. The author reported the page themselves as deliberate.
        #
        # **An equal-pitch row is not automatically a card row.** Weeks 1–8, months, station
        # numbers on a line: the intervals *are* the content, and equal spacing is the honest
        # drawing of an interval scale. So the row only counts as a template when nothing on
        # the page establishes that scale — no rule, band or baseline spanning the row. What
        # separates the two is not the geometry, it is whether the page says "this is a scale".
        pitch = _pitch_row(texts)
        if pitch and not card_row_reported and not _scale_context(page, pitch['band']):
            # **A header row over a grid is a table, not a card row.** The horizontal rhythm
            # of a table's header is identical to a card row's; what tells them apart is that
            # each cell has neighbours below it on the same x. 台账 p05 is a 9x5 matrix — 21
            # texts share one x, 6 share one y — and was reported as cards because this check
            # only ever looked along the baseline.
            stacked = _column_stack(page, pitch.get('cells') or [])
            if stacked < 2:
                audit.findings.append(Finding(
                    code='template-card-row', severity='info', page=page.label(),
                    message=f"{pitch['count']} 个等宽等距的文字格子排成一行，"
                            f"这一行上没有横贯的轴（基线 / 色带 / 刻度）——它读起来像一排卡片",
                    fix='要么给这排格子一条能读的轴（一条横贯的基线、一条色带、刻度），'
                        '让等距成为内容；要么打破均分：让其中一个明显更大、更重或更长。'
                        '（若你已经用一句单位说明交代了标度，这条可以不理——'
                        '工具量的是几何，读不到那句话）',
                    evidence={'shape': 'text-row', 'count': pitch['count'],
                              'pitch': round(pitch['pitch'], 1),
                              'labels': pitch['labels'],
                              'columnsBelow': stacked},
                ))
        if len(texts) >= 3:
            tops = [round(el.y / 10) for el in texts]
            lefts = [round(el.x / 10) for el in texts]
            # A left-aligned single column is a legitimate *data* layout (a ledger,
            # a numbered list): its rows carry structure. It is only a tell when the
            # page has no data object at all and no size contrast either.
            has_data = any(el.kind == 'data' for el in page.elements)
            sizes = {round(float(el.raw.get('size') or 24)) for el in texts}
            if (len(set(tops)) == len(texts) and len(set(lefts)) == 1
                    and not has_data and len(sizes) <= 2
                    and not (page.role == 'minimal' and len(texts) <= 3)):
                audit.findings.append(Finding(
                    code='template-stack', severity='info', page=page.label(),
                    message='所有文字左对齐成一条竖列，且没有字号层级，像模板填空',
                    fix='打破单列：让标题与正文横向错位、重叠，或让一段文字竖排',
                ))


def _check_floor_flattening(spec: Spec, audits: dict[str, PageAudit]) -> None:
    """Did the readability floor merge sizes the author meant to keep apart?

    **Not** "the engine raised a size" — that is the floor doing its documented job, and a
    9px caption becoming 14px is the whole point. The loss is *flattening*: written
    10 / 11 / 12 / 13, delivered 14 / 14 / 14 / 14, and the gradation the author built is
    gone before anyone sees a page.

    Narrow on purpose: one finding, deck scope, and only when two or more **distinct**
    declared sizes ended on the same delivered size. A deck with a single small size is
    raised and never reported, so this cannot become wallpaper on the forty-odd fixtures
    that declare `Microsoft YaHei` and one caption size.

    Why it lives in the report at all: the skill tells authors that making a footnote
    *really* small is the cheap way to widen the type span. 实验7 took that advice, wrote a
    five-step gradation, and shipped two steps — with `type-span-thin` silently satisfied
    by a giant numeral instead. **Advice the engine quietly undoes is worse than no advice**,
    and the only place it can be said is the report, because no rendered page shows it.
    """
    merged: dict[float, set[float]] = {}
    for page in spec.pages:
        for change in getattr(page, 'size_floor_changes', None) or []:
            merged.setdefault(round(float(change['to']), 2), set()).add(
                round(float(change['from']), 2))
    flattened = {to: sorted(was) for to, was in merged.items() if len(was) >= 2}
    if not flattened:
        return
    deck_audit = audits.setdefault('deck', PageAudit(page='deck', role='deck'))
    parts = [f'{" / ".join(f"{v:g}" for v in was)} → {to:g}' for to, was in sorted(flattened.items())]
    deck_audit.findings.append(Finding(
        code='size-flattened-by-floor',
        severity='info',
        page='deck',
        message=('你写的几个相邻字号被下限并成了同一档：' + '；'.join(parts)
                 + '——字阶比你写在 spec 里的窄'),
        # Mechanism, not taste: how to make the engine keep a size the author measured is
        # the DSL's business; what the page should look like is not the report's.
        fix='工具只报事实：这些层最终是同一个字号。要让那几档真的分开，'
            '把它们拉开到下限之上；或者那一层写 voiceRegister，等于声明你按那个字号'
            '量过盒子——下限会让路，代价是它会改报 register-below-floor',
        evidence={'flattened': {f'{to:g}': was for to, was in flattened.items()}},
    ))


def _check_density_rhythm(spec: Spec, audits: dict[str, PageAudit]) -> None:
    """The deck must breathe: dense pages and visual pages must both be present."""
    densities = [_density(page) for page in spec.pages]
    counts = Counter(densities)
    deck_audit = audits.setdefault('deck', PageAudit(page='deck', role='deck'))
    if len(spec.pages) >= 8:
        if counts.get('A', 0) == 0:
            deck_audit.findings.append(Finding(
                code='no-visual-page', severity='major', page='deck',
                message='整套没有任何 A 类视觉叙事页（封面/转场/留白）',
                # 硬规矩 7：原来写「插入 1–2 页 A 类页面」——一条配额，和已经删掉的
                # 「照片页 ≥12」是同一个形状。留下的是事实，和唯一真该问的那句。
                fix='工具量到的是密度分类的分布，不是这本册子要不要喘息。'
                    '一路到底是一个成立的节奏（备忘、附录、宣读稿）——'
                    '它请你回答一次：读者在哪里停？',
            ))
        if counts.get('C', 0) + counts.get('D', 0) == 0:
            deck_audit.findings.append(Finding(
                code='no-dense-page', severity='major', page='deck',
                message='整套没有 C/D 类信息页或解释页',
                fix='工具量到的是密度分类。一页一件事的册子本来就会这样，可以不理——'
                    '它问的是：主张背后的那些数和机制，是不是被压成一句话就交代完了',
            ))
        if len([d for d in densities if d in ('B', 'C', 'D')]) == len(densities):
            deck_audit.findings.append(Finding(
                code='no-rhythm', severity='minor', page='deck',
                message='所有页面都是高密度类型',
                fix='工具量到的是分布，这条不判决，只请你回答一次：'
                    '最吵的和最静的是哪两页，其余不像它们，你说得出理由吗',
            ))
    # a run of four identical density types reads as one long section
    #
    # `density-block` 退役的位置（R24 §3）。它量的是"连续四页都是 C 类"，而 C 类
    # 是密度分类的名字，不是读者的感受：连续四页数据页在一本数据书里是结构，不是缺陷。
    # 消融里它一共 3 条、牵涉 12 页，删掉后没有一页的版面需要改。真正要防的"整本一个
    # 调子"由 `no-rhythm`（全本无 A 类页）承担。原来这里还写着 `merit.diversity` 也管
    # 这件事——那个函数从未被实现过（`merit.py` 里只有一行 `# diversity ---` 的分节注释），
    # 2026-12-03 随整个 merit 评分层一起删除。


def _has_overlap(image: Element, texts: list[Element]) -> bool:
    for text in texts:
        if _overlap_area(image, text) > 0:
            return True
    return False


# ------------------------------------------------------------------ main ---

def audit(spec: Spec, render_result=None, rendered_pages: dict | None = None,
          deck_checks: list | None = None) -> dict:
    """Run every check and return the report object.

    `deck_checks` are extra callables run after the built-in deck-level checks, each called
    as `check(spec, audits, rendered_pages)`. They exist so a check that needs a reading the
    *caller* owns — `deck.intent` verification needs the per-page loudness that
    `runner._force` assembles — can participate in the same report and the same counts
    without `audit` learning how to compute that reading. Adding a check this way puts it in
    `findings`, `counts` and `write_report` like any other; it is not a side channel.
    """
    audits: dict[str, PageAudit] = {}
    rendered_pages = rendered_pages or {}
    if render_result is not None and not rendered_pages:
        for index, path in enumerate(getattr(render_result, 'pages', [])):
            if index < len(spec.pages):
                rendered_pages[spec.pages[index].label()] = path

    for page in spec.pages:
        measurements = resolve_page(page, spec.dna)
        comp = analyse(page, spec.dna, measurements)
        entry = PageAudit(page=page.label(), role=page.role, metrics=comp.as_dict())
        audits[page.label()] = entry
        _check_text(page, spec.dna, measurements, entry)
        _check_text_collision(page, spec.dna, measurements, entry)
        _check_forced_wrap(page, spec.dna, measurements, entry)
        _check_mark_text(page, spec.dna, measurements, entry)
        _check_rule_crossing(page, spec.dna, measurements, entry)
        _check_overlap(page, spec.dna, entry)
        _check_container(page, entry)
        _check_bars(page, entry)
        _check_value_binding(page, entry)
        _check_group_bounds(page, entry)
        _check_figures(page, spec.dna, entry)
        _check_mark_offsets(page, spec.dna, entry)
        _check_bar_offsets(page, entry)
        _check_unread_geometry(page, spec.dna, entry)
        _check_interval_width(page, spec.dna, entry)
        _check_absent_legend(page, entry)
        _check_positional_merge(page, entry)
        _check_column_collision(page, entry)
        _check_relations(page, getattr(spec, 'graph', None), entry)
        _check_geometry(page, comp, entry)
        _check_composition(page, comp, entry)
        _check_timidity(page, comp, entry)
        _check_load(page, entry)
        _check_focus(page, comp, entry)
        _check_contrast(page, spec.dna, entry, rendered_pages.get(page.label()))
        _check_images(page, entry, rendered_pages.get(page.label()))
        _check_image_sets(page, entry)
        _check_image_slices(page, entry)
        _check_blank(page, entry, rendered_pages.get(page.label()))

    _check_repetition(spec, audits)
    _check_repeated_gesture(spec, audits)
    _check_repeated_slot(spec, audits)
    _check_consistency(spec, audits)
    _check_templatism(spec, audits)
    _check_density_rhythm(spec, audits)
    _check_dna(spec, audits, rendered_pages)
    _check_dna_overridden(spec, audits)
    _check_colour_repaired(spec, audits)
    _check_register_floor(spec, audits)
    _check_floor_flattening(spec, audits)
    _check_font_installed(spec, audits)
    _check_font_is_default(spec, audits)
    _check_glyph_coverage(spec, audits)
    _check_type_span(spec, audits)
    _check_placeholder(spec, audits)

    for extra in deck_checks or []:
        extra(spec, audits, rendered_pages)

    deck_audit = audits.get('deck') or PageAudit(page='deck', role='deck')
    page_audits = [entry for entry in audits.values() if entry.page != 'deck']
    all_findings = [finding for entry in page_audits + [deck_audit] for finding in entry.findings]

    by_severity = Counter(finding.severity for finding in all_findings)
    # **`regenerate` names the pages that cannot ship, and nothing else.**
    #
    # It used to union `blocker` and `major`, which made it disagree with the verdict two
    # screens down: `verdict: pass` on the same report as `regenerate: [p05, p07]`. The
    # verdict said "deliverable" and the rewrite list said "rebuild these", and only the
    # second one changes behaviour, because a page gets redrawn when it is named, not when
    # its verdict is printed.
    #
    # Worse, five of the majors are pure taste -- `overcrowded`, `text-overload`,
    # `weak-focal-point`, `underfilled`, `repeated-layout`. Carrying them here meant the
    # audit was steering composition, which is the one lane it is forbidden to enter
    # (STATUS §0: 判据不许奖励胆量, 工具不许指路). `weak-focal-point`'s fix even reads
    # 「把主视觉推向三分线」, an instruction a model will apply to every page afterwards.
    #
    # `scripts/_r21_codes.py` has claimed 「报告印出来，不驱动择优」 about those codes for
    # several rounds. It was not true while this line said `major`. Now it is.
    #
    # **What keeps the lower bound alive is `MIN_CONTRAST_FLOOR`, not this list.** The
    # things that genuinely cannot ship -- clipped text, text printed twice, a figure whose
    # drawn length contradicts its own number, ink the same value as its paper -- are all
    # already `blocker`. Taste was the only thing riding along on `major`.
    regenerate = sorted({
        finding.page for finding in all_findings
        if finding.severity == 'blocker' and finding.page != 'deck'
    })

    if rendered_pages:
        visual_state = 'rendered'
    elif render_result is None:
        visual_state = 'not-rendered'
    else:
        visual_state = 'render-failed'

    # **没看过图，就不许说 pass。**
    #
    # 这三行原来只有两个分支：有 blocker 就 needs-work，否则 pass。于是关掉渲染器、
    # 一条像素都没量的时候，`visualReview` 老实写着 `not-rendered`，`counts` 全是 0，
    # 而判决照样是 `pass` —— 拿 `verdict` 当闸门的人会一路放行。缺失不是通过。
    #
    # `unreviewed` 是一个诚实的第三状态：几何看过了，像素没看过，所以「可交付」这个
    # 结论还没人下过。`check` / `audit` 两个 verb 永远走这条路，`compose` 渲染成功时
    # 才可能拿到 `pass`。
    if by_severity.get('blocker', 0) > 0:
        verdict = 'needs-work'
    elif visual_state != 'rendered':
        verdict = 'unreviewed'
    else:
        verdict = 'pass'

    return {
        'verdict': verdict,
        'visualReview': visual_state,
        'counts': {
            'pages': len(page_audits),
            'blocker': by_severity.get('blocker', 0),
            'major': by_severity.get('major', 0),
            'minor': by_severity.get('minor', 0),
            'info': by_severity.get('info', 0),
        },
        'regenerate': regenerate,
        'deck': deck_audit.as_dict(),
        'pages': [entry.as_dict() for entry in page_audits],
        'findings': [finding.as_dict() for finding in sorted(
            all_findings, key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.page))],
    }


def write_report(report: dict, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    return path
