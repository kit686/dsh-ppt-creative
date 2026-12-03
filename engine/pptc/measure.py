"""Text metrics without PowerPoint.

The audit engine must know how much room a paragraph really needs.  PowerPoint
does not expose that until it lays the slide out, so this module approximates
the same rules its renderer uses:

* CJK glyphs break anywhere, Latin breaks on spaces and hyphens;
* a line's advance is the sum of glyph advances plus per-character tracking;
* line height is the font's own ascent+descent scaled to the run size, times
  the paragraph's line-spacing factor (PowerPoint's single spacing is ~1.2 em);
* auto-fit ``shrink`` divides the usable box, so the estimate must shrink its
  font the same way to stay honest.

Real font files are used when available (Windows system fonts, or the
``fonts/`` folder of the engine).  When a family cannot be resolved the module
falls back to a width table proportional to the character class, which is
pessimistic on purpose: a false "overflow" costs a designer a second look, a
missed overflow ships a broken slide.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache

from PIL import ImageFont

# 真文件字体索引（本包的 font_table）：打开每个字体文件读它自己的 name 表，
# 家族名/字重/斜体全部来自文件本身。本文件下面那张 _FONT_FILES 只作为
# 「文件名别名」的最后兜底，且每个候选都必须真实存在才采用。
#
# 为什么改：那张表曾把 'Noto Sans SC' 与 'Source Han Sans SC' 直接映射到
# msyh.ttc（微软雅黑），于是 Noto 元素的量宽一直是雅黑的字形——错误且不可见，
# 因为估值本身看起来总是合理的。表是记忆，不是测量。
#
# 索引本身已在引擎内（font_table.py），不再靠 sys.path 塞 v2/：`engine/` 拷到
# 任何目录都要能量宽，这是 P2 的判据。
try:
    from .font_table import path_for as _ft_path_for, families as _ft_families
except Exception:  # 索引不可用时退回旧表，不影响纯命令行场景
    _ft_path_for = _ft_families = None

# family -> candidate files (first existing wins).  Index 0 is preferred.
_FONT_FILES = {
    'Microsoft YaHei': ['msyh.ttc', 'msyhbd.ttc', 'msyhl.ttc'],
    'Microsoft YaHei UI': ['msyh.ttc', 'msyhbd.ttc'],
    'Microsoft YaHei Light': ['msyhl.ttc', 'msyh.ttc'],
    'SimHei': ['simhei.ttf'],
    'SimSun': ['simsun.ttc'],
    'DengXian': ['Deng.ttf', 'Dengb.ttf', 'Dengl.ttf'],
    'DengXian Light': ['Dengl.ttf', 'Deng.ttf'],
    'DengXian Bold': ['Dengb.ttf', 'Deng.ttf'],
    'Alibaba PuHuiTi 3.0': ['AlibabaPuHuiTi-3-45-Light.ttf'],
    # `MiSans` was missing from this table, so `font_path_for('MiSans')` returned None
    # and every MiSans element fell through to the class-based estimate — the largest
    # single source of width error in the deck, and invisible because the estimate is
    # plausible. The file is installed; only the mapping was absent.
    'MiSans': ['MiSans-Regular.ttf'],
    # Only the Bold weight exists on this machine, and it is used for both weights:
    # measuring a regular run with the bold face is wrong in the wide direction, which
    # is the safe one, and the alternative — no font at all — is the estimate.
    'HarmonyOS Sans SC': ['HarmonyOS_Sans_SC_Regular.ttf', 'HarmonyOS_Sans_SC_Bold.ttf'],
    'Source Han Serif SC': ['Source Han Serif SC Heavy (TrueType).ttf'],
    # 这两条原本写作 ['msyh.ttc']——把 Noto / 思源宋体的量宽直接算成微软雅黑。
    # 现在交给 v2/fonts.py 按真文件解析；同源关系（Noto Sans SC ≡ 思源黑体）
    # 不再用「指向另一个字体文件」来表达，宁可解析不到、让上游走估值。
    'Source Han Sans SC': [],
    'Noto Sans': ['NotoSans-Regular.ttf', 'NotoSans-Bold.ttf'],
    'Noto Sans SC': [],
    'Source Sans 3': ['SourceSans3-Regular.ttf'],
    'Source Code Pro': ['SourceCodePro-Regular.ttf'],
    'Arial': ['arial.ttf', 'NotoSans-Regular.ttf'],
    'Arial Black': ['ariblk.ttf', 'arialbd.ttf', 'NotoSans-Bold.ttf'],
    'Georgia': ['georgia.ttf', 'NotoSans-Regular.ttf'],
    'Times New Roman': ['times.ttf', 'NotoSans-Regular.ttf'],
    'Segoe UI': ['segoeui.ttf', 'NotoSans-Regular.ttf'],
    'Impact': ['impact.ttf', 'ariblk.ttf', 'NotoSans-Bold.ttf'],
    'Consolas': ['consola.ttf', 'SourceCodePro-Regular.ttf'],
    'Cascadia Mono': ['CascadiaMono.ttf', 'consola.ttf', 'SourceCodePro-Regular.ttf'],
}

_SEARCH_DIRS = []

# One line's advance as a fraction of the font size, measured from real
# PowerPoint page exports at single line spacing. See ``line_height``.
LINE_ADVANCE_EM = 1.204

# Glyph advances under-report what PowerPoint actually lays out. Calibrated
# against ``TextRange2.BoundWidth`` on 61 clean single-line samples: median
# ratio 1.101, p90 1.164. See ``text_width`` for why this is corrected globally
# instead of per-check.
BOUND_SLACK = 1.10


def _search_dirs():
    if _SEARCH_DIRS:
        return _SEARCH_DIRS
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dirs = [
        os.path.join(here, 'fonts'),
        os.environ.get('SystemRoot', r'C:\Windows') + r'\Fonts',
        '/usr/share/fonts',
        '/Library/Fonts',
    ]
    # 用户级安装目录（HKCU 字体）也必须搜：PowerPoint 实际用的就是这里
    local = os.environ.get('LOCALAPPDATA')
    if local:
        dirs.insert(0, os.path.join(local, 'Microsoft', 'Windows', 'Fonts'))
    _SEARCH_DIRS.extend(dirs)
    return _SEARCH_DIRS


def _resolve(family: str, bold: bool, italic: bool) -> str | None:
    """先问真文件索引，再退回文件名别名表。**绝不把 A 家族解析成 B 家族的文件。**"""
    if _ft_path_for is not None:
        try:
            hit = _ft_path_for(family, bold=bold, italic=italic)
            if hit:
                return hit
        except Exception:
            pass

    for fam in (family, family + ' Bold'):
        names = _FONT_FILES.get(fam)
        if not names:
            continue
        for name in names:
            for directory in _search_dirs():
                path = os.path.join(directory, name)
                if os.path.exists(path):
                    return path
    return None


@lru_cache(maxsize=256)
def _load(path: str, size: int):
    try:
        return ImageFont.truetype(path, size=max(1, size))
    except Exception:
        return None


@lru_cache(maxsize=64)
def font_path_for(family: str, bold: bool = False, italic: bool = False) -> str | None:
    return _resolve(family or 'Microsoft YaHei', bold, italic)


def available_families() -> list[str]:
    """本机真实可解析的家族。有真文件索引时以索引为准，不再以别名表为准。"""
    if _ft_families is not None:
        try:
            return _ft_families()
        except Exception:
            pass
    return sorted(name for name in _FONT_FILES
                  if font_path_for(name) is not None)


# ---------------------------------------------------------------- widths ---

_CJK_RANGES = (
    (0x1100, 0x115F), (0x2E80, 0x303E), (0x3041, 0x33FF), (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF), (0xA000, 0xA4CF), (0xA960, 0xA97F), (0xAC00, 0xD7A3),
    (0xF900, 0xFAFF), (0xFE10, 0xFE19), (0xFE30, 0xFE6F), (0xFF00, 0xFF60),
    (0xFFE0, 0xFFE6), (0x1F300, 0x1F64F), (0x1F900, 0x1F9FF),
)


def is_wide(ch: str) -> bool:
    code = ord(ch)
    for low, high in _CJK_RANGES:
        if low <= code <= high:
            return True
    return unicodedata.east_asian_width(ch) in ('W', 'F')


def _coverage(path: str | None) -> dict:
    """Which code points a font actually draws, and which fall back to the system.

    PowerPoint does **font fallback per glyph**: a run tagged ``Source Code Pro``
    that contains Chinese gets the Latin face for ``Stanford`` and the East Asian
    face (Microsoft YaHei by default) for ``条长``. The run's typeface does not
    change; only the glyph does. A measurer that asks one font for every
    character therefore gets the .notdef advance for every CJK glyph, and a
    fallback face's .notdef box is usually *the same width as the Latin advance*
    — 154/256 em for Source Code Pro — so Chinese is measured at 0.6 em when
    PowerPoint draws it at 1.0 em.

    That is not a rounding error: it is a 40% under-estimate on every mixed
    string, which is how p15's source line measured one line and drew two, with
    its real bottom at 719px on a 720px canvas.

    Reading the cmap is the only way to know: PIL happily returns a width for a
    glyph the font does not have.
    """
    key = path or ''
    cached = _COVERAGE.get(key)
    if cached is not None:
        return cached
    entry = {'path': path, 'covers': set(), 'cjk': False}
    if path:
        try:
            from fontTools.ttLib import TTFont

            font = TTFont(path, fontNumber=0, lazy=True)
            for table in font['cmap'].tables:
                entry['covers'].update(table.cmap.keys())
            font.close()
        except Exception:
            entry['covers'] = set()
    _COVERAGE[key] = entry
    return entry


def _fallback_font() -> tuple:
    """The face PowerPoint substitutes for glyphs a Latin run does not contain.

    Microsoft YaHei is the East Asian default on a zh-CN machine, and it is also
    what the engine's own ``Noto Sans SC`` mapping resolves to, so one face
    serves both cases. Read once, at probe size, and reused.
    """
    if '_fb' in _COVERAGE:
        return _COVERAGE['_fb']
    path = _resolve('Microsoft YaHei', False, False) or _resolve('Noto Sans SC', False, False)
    font = _load(path, 256) if path else None
    _COVERAGE['_fb'] = (font, path)
    return _COVERAGE['_fb']


_COVERAGE: dict = {}


def _east_asian_ambiguous() -> frozenset:
    """Characters whose *width* depends on the script context, per Unicode.

    `unicodedata.east_asian_width` returns 'A' for these — `·`, `×`, `°`, `±`,
    en/em dashes, and a few hundred more. Their advance is one em in an East-Asian
    context and the face's own advance otherwise, and every run this engine emits
    carries `ea="zh-CN"`, so in this deck they are always wide.

    Computed once over the BMP rather than typed out: a hand-written list would be
    the dots that happened to bite, and the next `×` would be measured narrow again.
    """
    cached = _COVERAGE.get('_ambiguous')
    if cached is not None:
        return cached
    wide = frozenset(
        ch for ch in map(chr, range(0x20, 0x3000))
        if unicodedata.east_asian_width(ch) == 'A'
    )
    _COVERAGE['_ambiguous'] = wide
    return wide


_EAST_ASIAN_AMBIGUOUS: frozenset | None = None  # filled lazily; see `text_width`


def text_width(text: str, family: str, size_px: float, bold: bool = False,
               tracking_px: float = 0.0) -> float:
    """Advance width of one line, in design units (px).

    Measures the way PowerPoint *draws*: per glyph, through the run's face when
    that face has the glyph, through the system's East Asian fallback when it
    does not. See ``_coverage`` for why asking one font for the whole string is
    wrong on mixed Chinese/Latin text.
    """
    if not text:
        return 0.0
    global _EAST_ASIAN_AMBIGUOUS
    if _EAST_ASIAN_AMBIGUOUS is None:
        _EAST_ASIAN_AMBIGUOUS = _east_asian_ambiguous()
    path = font_path_for(family, bold)
    probe = 256
    font = _load(path, probe) if path else None
    fallback, fallback_path = _fallback_font()
    total = 0.0
    # Negative tracking is bounded so it can never make a layout impossible.
    #
    # Negative `a:spc` is how a display numeral is set tight, and a big value is
    # legitimate: p14's `280` carries -9 per glyph at 210px. Applying it literally
    # is correct *as ink*, and PowerPoint does the same — it reports those numerals
    # 411px wide in a 480px box. But a line of 18 CJK glyphs also carries its
    # tracking, and there the same literal arithmetic lets the model believe any
    # width is possible, at which point a "does it fit" question has no answer.
    #
    # The floor is where tracking stops closing the glyph gap and starts backing
    # glyphs into each other: a CJK glyph is 1.0 em, so -0.6 em closes 60% of it.
    # Beyond that the text is unreadable and the author has a different problem.
    tracking_floor = -0.6 * float(size_px)
    if font is not None:
        coverage = _coverage(path)['covers']
        # Fall back **per glyph**, only for the glyphs this face does not draw.
        # The first version of this code raised a single `use_fallback` flag when the
        # string contained *any* missing glyph and then sent the whole string through
        # the fallback face, which measured `AAAAAAAAAA` in Arial at YaHei's advance —
        # 140.6px where PowerPoint draws 138.8 and Arial's own hmtx says 133.6. A
        # mixed string has both kinds of glyph in it, and the fallback is a property of
        # the glyph, not of the paragraph.
        for ch in text:
            if ch in _EAST_ASIAN_AMBIGUOUS:
                # A glyph the face *has* is not always the glyph PowerPoint uses.
                # `·` (U+00B7) exists in Source Code Pro at 0.27 em, and PowerPoint
                # still lays it out at 1.0 em, because with `ea="zh-CN"` on the run the
                # East-Asian width class of the character decides, not the Latin
                # glyph's advance. p01's eyebrow `EVIDENCE · NOT · HYPE` measured
                # 250.35 against an ink of 268.40 — 9.02px per dot, which is exactly
                # the difference between the Latin glyph and one em.
                #
                # East-Asian *ambiguous* characters are precisely the ones whose width
                # depends on context. In a CJK-tagged run they are wide. Reading the
                # class from `unicodedata` rather than hard-coding a list keeps this
                # true for the whole class instead of for the dots that showed up.
                advance = probe * 1.0
            elif ch not in coverage:
                advance = _fallback_advance(ch, fallback, probe)
            else:
                try:
                    advance = float(font.getlength(ch))
                except Exception:
                    advance = _fallback_advance(ch, fallback, probe)
            total += advance
    else:
        for ch in text:
            if ch == ' ':
                total += probe * 0.28
            elif is_wide(ch):
                total += probe * 0.99
            elif ch.isupper():
                total += probe * 0.66
            else:
                total += probe * 0.53
    # `BOUND_SLACK` is calibrated, not guessed — and it is calibrated on synthetic
    # single-line samples rather than on this deck's shapes.
    #
    # The deck-based calibration said 1.10 with a p90 of 1.164, but those samples
    # carried layout the measurement did not model (element-level `transform:
    # uppercase`, per-run tracking, inset), so the number absorbed errors that belong
    # to the caller. A deck built for the purpose — one box per sample, `wrap: off`,
    # inset 0, one run, no transforms — puts the same comparison at median 0.944:
    # the model, with this factor, is already slightly wide for MiSans, HarmonyOS Sans
    # SC and Microsoft YaHei, and exactly right for the one sample that does have
    # tracking (`0123456789` at 1.034).
    #
    # So the factor's job is narrow: cover the faces whose advances are genuinely
    # larger than what `getlength` reports, which in the sample set is Consolas
    # (0.785) and Segoe UI (0.870) — the two aliases that resolve to files other than
    # the family PowerPoint actually substitutes. 1.0 is therefore the honest floor
    # for the families this engine measures directly, and the remaining gap for those
    # two is reported rather than multiplied into every page.
    tracking = max(float(tracking_px), tracking_floor)
    # `BOUND_SLACK` applies to the **glyphs only**, never to the letter-spacing.
    #
    # The first version multiplied the whole advance, tracking included. Calibrating
    # on a synthetic sweep shows why that cannot be right: PowerPoint's letter-spacing
    # adds a fixed amount per boundary regardless of how the glyphs were measured, so
    # scaling it invents spacing the author did not ask for. p01's folio declares 1.6
    # and inks 66.1; the glyphs are 37.1 and seven boundaries at 1.6 give 48.3 — the
    # gap is PowerPoint's own tracking law (`perGap ≈ 0.0163·spc − 0.72`, fitted over
    # six `spc` values), not a glyph-width error, and multiplying it by a slack factor
    # conflates the two.
    return (total * BOUND_SLACK * (float(size_px) / probe)
            + tracking * max(0, len(text) - 1))


def _fallback_advance(ch: str, fallback, probe: int) -> float:
    """One glyph's advance from the fallback face, or a class-based estimate.

    The estimate errs wide on purpose: `1.0 em` for a wide glyph is what a CJK
    face actually advances, and over-reporting a line's width costs a designer a
    second look while under-reporting ships text past the bottom of the slide.
    """
    if ch in ' \t':
        return probe * (0.28 if fallback is None else 0.30)
    if fallback is not None:
        try:
            width = float(fallback.getlength(ch))
            if width > 0:
                return width
        except Exception:
            pass
    return probe * (1.0 if is_wide(ch) else 0.58)


def line_height(family: str, size_px: float) -> float:
    """One line's advance, in design units.

    Measured against real PowerPoint output (``engine/calibrate_metrics.py``):
    the advance is exactly ``1.204 em`` at single spacing for every family tested,
    including CJK faces whose raw font box is much larger (Microsoft YaHei reports
    1.32 em ascent+descent). Using the font's own metrics over-estimates by ~12%
    and manufactures overflow findings on text that renders perfectly, so the
    empirical constant wins over the font table.
    """
    return float(size_px) * LINE_ADVANCE_EM


_BREAK_AFTER = set(' -—–/·、，。；：」』）】》,.;:!?)]}')
_NO_LINE_START = set('，。、；：！？）】」』%,.;:!?)]}·')

# A bracket pair is one unit: `《Attention Is All You Need》` may not be split with
# the opening mark on one line and the closing mark on the next. That is the same
# 避头尾 rule as "no line starts with a comma", applied to the *pair* rather than
# to the two glyphs separately — and applying it to the glyphs separately is what
# failed: the repair pass could not pull `》` back onto `Attention Is All You Need`
# because the merge was wider than the measure, so it gave up and the quote opened
# one line and closed the next.
#
# Gluing the pair makes the question disappear instead of answering it twice: there
# is no break opportunity inside `《…》`, so no repair is needed. If the glued run is
# itself wider than the measure, the fallback splits it per glyph, which is the
# honest outcome for a phrase nobody can hyphenate.
_BRACKET_PAIRS = {'（': '）', '《': '》', '「': '」', '『': '』', '【': '】', '(': ')'}
_CLOSING_BRACKETS = set(_BRACKET_PAIRS.values())


def _merge_brackets(tokens: list[str]) -> list[str]:
    """Fold each `…` bracket span into a single atomic token."""
    out: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        closer = _BRACKET_PAIRS.get(token.strip())
        if closer is None or token.strip() != token:
            out.append(token)
            index += 1
            continue
        depth = 1
        span = [token]
        cursor = index + 1
        while cursor < len(tokens) and depth:
            piece = tokens[cursor]
            span.append(piece)
            stripped = piece.strip()
            if stripped and stripped[0] in _BRACKET_PAIRS:
                depth += 1
            elif stripped and stripped[-1] == closer:
                depth -= 1
            cursor += 1
        if depth:
            # An unclosed bracket is not a unit: leave the tokens as they were so
            # the ordinary rules apply rather than swallowing the rest of the text.
            out.append(token)
            index += 1
            continue
        out.append(''.join(span))
        index = cursor
    return out


def _tokens(text: str):
    """Split into break opportunities: CJK chars are single, Latin words whole.

    **A decimal point is not a break opportunity.** `.` is in `_BREAK_AFTER` because
    it ends an English sentence, and the tokenizer could not tell that use from the
    one inside `43.9%`. So a number was split at its own point: p05's timeline
    carried `MMLU 得分 43.9%` as the lines `MMLU 得分 43.` and `9%，把…`, which the
    preservation audit reads as the number `43.9` being dropped — correctly, because
    a reader sees `43.` and `9%`.

    The two uses are told apart by what flanks the point: digits on both sides is a
    decimal, anything else ends a sentence. `v1.2`, `3.5 天` and `43.9%` stay whole;
    `…下降.` still breaks after the stop.
    """
    out = []
    buf = ''
    length = len(text)
    for index, ch in enumerate(text):
        if is_wide(ch):
            if buf:
                out.append(buf)
                buf = ''
            out.append(ch)
        elif ch in ' \t':
            if buf:
                out.append(buf)
                buf = ''
            out.append(' ')
        elif (ch == '.' and buf and buf[-1].isdigit()
              and index + 1 < length and text[index + 1].isdigit()):
            buf += ch
        elif ch in _BREAK_AFTER and ch != ' ':
            buf += ch
            out.append(buf)
            buf = ''
        else:
            buf += ch
    if buf:
        out.append(buf)
    return _merge_brackets(out)


@dataclass
class ParagraphShape:
    lines: list[str] = field(default_factory=list)
    width: float = 0.0
    height: float = 0.0
    overflows_width: bool = False
    widest_line: float = 0.0


def wrap(text: str, family: str, size_px: float, max_width: float,
         bold: bool = False, tracking_px: float = 0.0,
         allow_wrap: bool = True, max_lines: int = 0) -> ParagraphShape:
    """Greedy wrap that mirrors PowerPoint's CJK-aware line breaking.

    Two CJK rules are honoured, because ignoring them is what makes a measured
    box disagree with the rendered page:

    * a closing punctuation mark may not open a line (避头尾), so it is pulled
      back onto the previous line;
    * pulling it back may push that line past the measure, in which case the last
      glyph of the previous line moves down *with* the punctuation instead of
      overflowing. Gluing without this second step is how a correctly wrapped
      paragraph ends up reporting a 2% overflow on every caption.
    """
    shape = ParagraphShape()
    if max_width <= 0:
        return shape
    source_lines = str(text).split('\n')
    lines: list[str] = []
    overflow = False
    for source in source_lines:
        if not allow_wrap:
            lines.append(source)
            continue
        tokens = _tokens(source) if not allow_wrap else _fit_tokens(
            _tokens(source), family, size_px, max_width, bold, tracking_px)
        current = ''
        for token in tokens:
            candidate = current + token
            probe = candidate.rstrip()
            width = text_width(probe, family, size_px, bold, tracking_px)
            if width <= max_width or current == '':
                current = candidate
                continue
            if text_width(probe, family, size_px, bold, tracking_px) > max_width and token == ' ':
                continue
            lines.append(current.rstrip())
            current = '' if token == ' ' else token
        if current.strip() or not lines:
            lines.append(current.rstrip())

    # An atomic token wider than the whole measure still has to be broken, or the
    # box overflows on text the engine wrapped itself. `_fit_tokens` has already done
    # that for a token that could never fit; this catches a fragment that only
    # became over-wide because of how the line was assembled.
    #
    # Only when the author allowed wrapping. A `wrap: false` label is a single line by
    # contract — an axis tick, an event name above a peak — and splitting it produces
    # two lines in a 15pt box, which is a `text-overflow-y` blocker 15px tall on a page
    # that was passing. A label too wide for its box is `text-overflow-x`, reported
    # once, honestly; a label silently reflowed into two lines inside one line's height
    # is a different failure wearing the first one's name.
    if allow_wrap:
        # Split over-wide lines, then repair line-starting marks, then split again.
        #
        # These two steps fight: `_attach_closers` pulls a mark back onto the line
        # above, which can push *that* line over the measure — p05's timeline caption
        # grew a 176.7px line inside a 145.86px column this way, and the audit reported
        # it as `text-overflow-x` on text the breaker had produced itself. Running the
        # splitter only once, before the repair, leaves the repair's output unchecked.
        #
        # Two passes, then keep the result as it stands. Two is enough for the case
        # that exists (a repaired line needs splitting once); iterating to a fixed
        # point would let the repair keep pulling a mark back into a line that keeps
        # being re-split, and could cycle. Whatever survives the second pass is
        # reported by `overflows_width` below instead of being hidden.
        lines = _wrap_pass(lines, family, size_px, max_width, bold, tracking_px)
        lines = _attach_closers(lines, family, size_px, max_width, bold, tracking_px)
        lines = _wrap_pass(lines, family, size_px, max_width, bold, tracking_px)
        lines = _attach_closers(lines, family, size_px, max_width, bold, tracking_px)

    # A box is only over-wide when a *breakable* line is: an unbreakable run
    # (a long URL, a 300px number) is a content problem reported elsewhere.
    widest = 0.0
    for line in lines:
        line_width = text_width(line, family, size_px, bold, tracking_px)
        widest = max(widest, line_width)
        if line_width > max_width * 1.035 and len(_tokens(line)) > 1:
            overflow = True
    shape.lines = lines
    shape.widest_line = widest
    shape.width = widest
    shape.height = len(lines) * line_height(family, size_px)
    shape.overflows_width = overflow or bool(max_lines and len(lines) > max_lines)
    return shape


def _wrap_pass(lines: list[str], family: str, size_px: float, max_width: float,
               bold: bool, tracking_px: float) -> list[str]:
    """Re-flow every line that cannot fit its own measure, greedily.

    Not `_split_oversize`'s single cut: that function breaks the line once, which
    is right for a token that could never fit but wrong for a line the repair
    lengthened. p05's caption line was cut into 136.2 + `练` (11.4px) — two lines
    where one 136.2px line and a normal re-flow would have done, and the orphan
    glyph is a worse page than the overflow it replaced.

    So an over-wide line is re-flowed from its own text with the same greedy rule
    that produced every other line. A line that fits is returned untouched, which
    is what keeps this idempotent.
    """
    out: list[str] = []
    for line in lines:
        if (text_width(line, family, size_px, bold, tracking_px)
                <= max_width * 1.005 or len(line) < 2):
            out.append(line)
            continue
        current = ''
        for token in _tokens(line):
            candidate = current + token
            if current and (text_width(candidate.rstrip(), family, size_px, bold,
                                       tracking_px) > max_width
                            and token != ' '):
                out.append(current.rstrip())
                current = token
            else:
                current = candidate
        if current.strip():
            out.append(current.rstrip())
    return out or lines


def _split_oversize(line: str, family: str, size_px: float, max_width: float,
                    bold: bool, tracking_px: float) -> list[str]:
    """Break one over-wide line, respecting bracket pairs and Latin words.

    Only called for a line that cannot fit at all. The line is re-tokenized *without*
    the bracket merge (so the inner words are breakable), greedily re-flowed, and the
    two marks are re-attached to the outside of the result: ``《`` to the first
    fragment, ``》`` to the last.

    The marks are reserved for **during** the reflow, not added afterwards. Adding
    them afterwards is what produced ``《Attention Is All You Nee`` / ``d》，``: the
    fragment was reflowed to the full measure, then the opening mark was prepended
    and pushed it one glyph over, and the closer-repair moved a letter of a Latin
    word down to balance it. Reserving one glyph width on each end means no fragment
    is ever over-wide for a reason the splitter did not account for.
    """
    opener = ''
    closer = ''
    body = line.strip()
    if body and body[0] in _BRACKET_PAIRS:
        opener = body[0]
        body = body[1:]
        # The closer is re-attached only when it was actually on this line. The
        # greedy pass above may already have pushed it to the next line together
        # with the comma that follows it (`》，`), and re-attaching it here as well
        # would print the mark twice — which is exactly what happened on p05's
        # Transformer caption before this check existed.
        expected = _BRACKET_PAIRS[opener]
        if body.endswith(expected):
            closer = expected
            body = body[:-1]
    if not body:
        return [line]
    reserve = 0.0
    if opener:
        reserve += text_width(opener, family, size_px, bold, tracking_px)
    if closer:
        reserve += text_width(closer, family, size_px, bold, tracking_px)
    ceiling = max_width * 1.005 - reserve

    out: list[str] = []
    current = ''
    for token in _raw_tokens(body):
        candidate = current + token
        if current and text_width(candidate.rstrip(), family, size_px, bold,
                                  tracking_px) > ceiling:
            # A trailing space is invisible at the end of a line, so the fragment is
            # stripped; what must *not* be dropped is the space that separates two
            # fragments when the break happens exactly at a space. That space is
            # carried at the head of the next fragment instead of the tail of this
            # one, which is why the branch below assigns `token` rather than ''.
            out.append(current.rstrip())
            current = token
        else:
            current = candidate
    if current.strip():
        out.append(current.rstrip())
    if not out:
        return [line]
    out[0] = opener + out[0]
    out[-1] = out[-1] + closer
    return [piece for piece in out if piece.strip()]


def _fit_tokens(tokens: list[str], family: str, size_px: float, max_width: float,
                bold: bool, tracking_px: float) -> list[str]:
    """Split any atomic token that is wider than the measure, before laying it out.

    An atomic token exists so that a Latin word or a quoted phrase is not cut when
    the line *could* have broken somewhere else. When it cannot fit on a line of its
    own, keeping it atomic is not preserving readability — it is guaranteeing a
    `text-overflow-x` on type the engine broke itself. So the rule is: atomic while
    it fits, breakable when it does not.
    """
    out: list[str] = []
    for token in tokens:
        if token.isspace() or text_width(token, family, size_px, bold,
                                         tracking_px) <= max_width * 1.005:
            out.append(token)
            continue
        out.extend(_split_oversize(token, family, size_px, max_width, bold,
                                   tracking_px))
    return out


def _attach_closers(lines: list[str], family: str, size_px: float,
                    max_width: float, bold: bool, tracking_px: float) -> list[str]:
    """No line may open with a closing mark, whatever produced the break.

    Two producers exist — the greedy pass, and the token splitter above — and only
    the first one knew about 避头尾. So a split inside a quoted phrase could leave
    ``》`` at the head of the next line, which is the same defect as ``，`` at the
    head of a line and reads just as wrong. Repairing it here rather than in each
    producer means the rule holds for the output, not for the algorithm.

    The repair moves the previous line's last **word**, not its last glyph. Moving a
    single glyph is the classic implementation and it is wrong for mixed script: it
    cut ``Transformer`` into ``Transforme`` / ``r，`` on p05, because the closer did
    not fit and one character was sacrificed to make room. A word is the smallest
    unit that may cross a line boundary here, so a word is what moves.
    """
    index = 1
    while index < len(lines):
        head = lines[index]
        stripped = head.strip()
        if not stripped or stripped[0] not in (_NO_LINE_START | _CLOSING_BRACKETS):
            index += 1
            continue
        previous = lines[index - 1]
        merged = previous + head
        if (text_width(merged, family, size_px, bold, tracking_px)
                <= max_width * 1.005):
            lines[index - 1] = merged
            lines.pop(index)
            continue
        # Move the last *breakable unit* of the previous line down, together with
        # the mark. For Latin that unit is a word — moving a letter is what cut
        # `Transformer` into `Transforme` / `r，` on p05. For CJK the unit is a
        # single glyph: there is no such thing as half a character, and a Chinese
        # line breaks between any two characters, so moving one is the ordinary
        # repair rather than a butchery.
        #
        # One unit, and then the receiving line is left as it is even if it is now
        # over the measure. Moving more is tempting and wrong: a loop that keeps
        # pulling units down until the line fits can absorb an entire sentence, so
        # p05's caption became `正式同行评审的主流大模型，登上 Nature 封面，训练` — 273px in
        # a 145.86px column, one line and one overflow traded for another. The
        # over-wide line is caught downstream by the greedy pass's own splitting and
        # reported honestly; silently building a bigger line is not a repair.
        keep, move = _split_tail(previous)
        if keep:
            lines[index - 1] = keep
            lines[index] = f'{move}{head}'
            index += 1
            continue
        # One unbreakable word fills the whole line and the mark still does not fit.
        # Two things can be done and only one of them is right:
        #
        #   * put the mark at the head of the next line — a closing comma starting a
        #     line, which is the defect this function exists to remove, or
        #   * let the line be *one glyph* over the measure.
        #
        # The second is correct whenever the overhang is smaller than the mark itself,
        # and it is what a typesetter does: 追い込み is preferred to 追い出し when the
        # push-out would move a whole word. Declining to move a word and then printing
        # the mark at the line head is the worst of both — that is how
        # `，8 块 GPU` appeared at narrow measures.
        if text_width(move + head, family, size_px, bold, tracking_px) <= max_width:
            lines[index - 1] = previous + head
            lines.pop(index)
            continue
        index += 1
    return [line for line in lines if line.strip()] or ['']


def _split_tail(line: str) -> tuple[str, str]:
    """Split a line into (keep, moved) where moved is its last breakable unit.

    ``moved`` is empty when the line is one unbreakable Latin word, which is the
    case the caller must not paper over by taking a single letter.
    """
    body = line.rstrip()
    if not body:
        return '', ''
    cut = len(body)
    while cut > 0 and not body[cut - 1].isspace():
        cut -= 1
    if cut > 0:
        keep, move = body[:cut].rstrip(), body[cut:].strip()
        if keep:
            return keep, move
    last = body[-1]
    if not is_wide(last):
        return '', ''
    return body[:-1].rstrip(), last


def _raw_tokens(text: str) -> list[str]:
    """`_tokens` without the bracket merge: the inner words of a quoted phrase."""
    out = []
    buf = ''
    for ch in text:
        if is_wide(ch):
            if buf:
                out.append(buf)
                buf = ''
            out.append(ch)
        elif ch in ' \t':
            if buf:
                out.append(buf)
                buf = ''
            out.append(' ')
        elif ch in _BREAK_AFTER and ch != ' ':
            buf += ch
            out.append(buf)
            buf = ''
        else:
            buf += ch
    if buf:
        out.append(buf)
    return out


def measure_block(paragraphs, family: str, size_px: float, max_width: float,
                  bold: bool = False, tracking_px: float = 0.0,
                  line_spacing: float = 1.0, space_after_px: float = 0.0,
                  allow_wrap: bool = True) -> ParagraphShape:
    total_h = 0.0
    widest = 0.0
    all_lines: list[str] = []
    overflow = False
    count = 0
    for para in paragraphs:
        shape = wrap(para, family, size_px, max_width, bold, tracking_px, allow_wrap)
        count += 1
        total_h += shape.height * float(line_spacing)
        if count < len(paragraphs):
            total_h += space_after_px
        widest = max(widest, shape.widest_line)
        all_lines.extend(shape.lines)
        overflow = overflow or shape.overflows_width
    return ParagraphShape(lines=all_lines, width=widest, height=total_h,
                          overflows_width=overflow, widest_line=widest)


def auto_shrink(paragraphs, family: str, size_px: float, box_w: float, box_h: float,
                bold: bool, tracking_px: float, line_spacing: float,
                space_after_px: float, allow_wrap: bool, floor: float = 6.0) -> float:
    """Largest size <= size_px whose block fits the box (PowerPoint shrink-fit)."""
    size = float(size_px)
    while size > floor:
        shape = measure_block(paragraphs, family, size, box_w, bold, tracking_px,
                              line_spacing, space_after_px, allow_wrap)
        if not shape.overflows_width and shape.height <= box_h + 0.5:
            return size
        size *= 0.94
    return floor
