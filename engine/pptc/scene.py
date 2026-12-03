"""Deck spec model: Visual DNA, page records, and strict validation.

A *spec* is the design document the agent writes before any PowerPoint exists.
It is deliberately close to a designer's language — palette, type scale, page
intent, layers — and deliberately free of PowerPoint vocabulary, so the layout
engine can place things wherever the concept demands instead of snapping to a
template grid.

Validation is strict and returns *all* problems at once.  A silently repaired
spec teaches the agent nothing; a numbered list of the exact paths that are
wrong lets it fix the script and re-run the build in one step.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

from .common import CANVAS_H, CANVAS_W, EDGE_CUT, parse_color
from . import fill

# 例库（`examples/` + `library.py`）与它支撑的 `example-echo` 已在 P3 删除：
# 那是旧插件图表提案体系的输入，v2 的 spec 只写关系不写提案，对本项目没有输入。
# 留着它只会每次都报一条 `example-unavailable`，让「检查没跑」看起来像「检查通过」。


PAGE_ROLES = {
    'cover', 'statement', 'data', 'diagram', 'gallery', 'quote', 'timeline',
    'minimal', 'closing', 'section', 'comparison', 'process', 'case', 'explain',
    'table', 'matrix', 'summary',
}

# The density controller's vocabulary. A page declares what job it does, and the
# audit measures whether the information load matches that job. These are not
# templates — they are budgets. Two C pages can look nothing alike.
DENSITY_TYPES = {'A', 'B', 'C', 'D'}

DENSITY_LABEL = {
    'A': '视觉叙事', 'B': '观点论证', 'C': '信息展示', 'D': '复杂解释',
}

# Role -> the density type it implies when the page does not say.
ROLE_DENSITY = {
    'cover': 'A', 'section': 'A', 'closing': 'A', 'quote': 'A', 'minimal': 'A',
    'statement': 'B', 'comparison': 'B', 'summary': 'B',
    'data': 'C', 'gallery': 'C', 'case': 'C', 'table': 'C', 'timeline': 'C',
    'diagram': 'D', 'process': 'D', 'explain': 'D', 'matrix': 'D',
}

ANCHORS = {'top-left', 'top', 'top-right', 'left', 'center', 'right',
           'bottom-left', 'bottom', 'bottom-right'}

ELEMENT_KINDS = {
    'rect', 'ellipse', 'line', 'polygon', 'path', 'text', 'image', 'group',
    'data', 'rule', 'arc', 'number', 'spacer', 'frame', 'ring',
}

# 逐元素入场的词表。**五个，全部是"东西怎么到位置上"**，没有一个是"怎么动"。
#
# 这不是一份效果菜单：菜单会让人挑效果，而这里要回答的是"这一页的东西凭什么按这个
# 顺序出现"。所以词表给的是**语义**，不是预设名（`rise` 不是 `fly in from bottom`）：
#
#   rise   从下方就位 —— 落坐标、落结论
#   fade   就地显影   —— 关系、连接、补充
#   wipe   横向刷出   —— 一条轴、一段时间、一条基线
#   grow   尺度展开   —— 一个量、一个字、一处对比
#   none   明确不参与 —— 家具（页脚、页码、来源行）
#
# **`none` 是这份词表里最重要的一项。** 没有它，作者要么让页脚也跟着飞进来，
# 要么整页都不敢动。真实讲稿里，家具必须先在那儿。
ENTER_EFFECTS = {'rise', 'fade', 'wipe', 'grow', 'none'}


class SpecError(Exception):
    """Raised with the complete list of validation problems."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__('spec invalid:\n  - ' + '\n  - '.join(problems))


# ------------------------------------------------------------------- DNA ---

DEFAULT_DNA = {
    'palette': {
        'ink': '#0A0A0B',
        'paper': '#F4EFE6',
        'accent': '#FF4A1C',
        'muted': '#8C8781',
        'cool': '#7FD2FF',
    },
    'background': '#0A0A0B',
    'foreground': '#F4EFE6',
    'fonts': {
        'display': 'HarmonyOS Sans SC',
        # **Not `Microsoft YaHei`.** This is the stack a deck gets when it declares nothing,
        # and an operating-system family here made `audit._check_font_is_default` fire on a
        # deck whose author had chosen nothing at all — the engine's own fallback wearing the
        # author's name. `MiSans` is installed, resolves, and is a choice.
        'body': 'MiSans',
        'serif': 'Source Han Serif SC',
        'mono': 'Source Code Pro',
    },
    'type_scale': [112, 76, 52, 34, 24, 18, 14],
    'radius': 0,
    'grain': 0.05,
}



def _surface_for(page_raw: dict, role: str, dna) -> str | None:
    """The page's own surface colour, from the DNA's per-role surface strategy.

    An art direction decides *which* surfaces the deck lives on — a journal register
    is paper-led, a cinema register is image-led — and a page that says nothing about
    its background must inherit that decision rather than silently becoming another
    dark page. This is the mechanism behind "each page may look different, but they
    belong to one world".
    """
    background = page_raw.get('background')
    if isinstance(background, dict) and (background.get('color') or background.get('fill')):
        return None
    art = (dna.raw or {}).get('art') or {}
    surfaces = art.get('surface') or {}
    name = surfaces.get(role) or surfaces.get('default')
    if not name:
        return None
    return dna.color(str(name))


@dataclass
class Dna:
    palette: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_DNA['palette']))
    background: str = DEFAULT_DNA['background']
    foreground: str = DEFAULT_DNA['foreground']
    fonts: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_DNA['fonts']))
    type_scale: list[int] = field(default_factory=lambda: list(DEFAULT_DNA['type_scale']))
    radius: float = 0.0
    grain: float = 0.05
    lattin: dict[str, str] = field(default_factory=dict)
    art: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def load(raw: dict | None) -> 'Dna':
        raw = raw or {}
        # **A palette is a mapping, and saying so is this function's job.**
        #
        # `"palette": ["#171A1B", "#EFEDE6"]` — a list — used to raise
        # `AttributeError: 'list' object has no attribute 'items'` from the line below.
        # That was survivable while `opres._color` (the ops resolver) caught it first and
        # turned it into 「palette 要写成对象」. The ops path was deleted on 2026-12-02, so
        # the bare AttributeError is what an author sees now. Same guard, moved to where the
        # shape is actually consumed.
        for key in ('palette', 'fonts', 'fontsLatin'):
            value = raw.get(key)
            if value is not None and not isinstance(value, dict):
                raise SpecError([f'deck.dna.{key}: must be an object of name → value, '
                                 f'got {type(value).__name__} ({value!r})'])
        palette = dict(DEFAULT_DNA['palette'])
        palette.update({str(k): str(v) for k, v in (raw.get('palette') or {}).items()})
        fonts = dict(DEFAULT_DNA['fonts'])
        fonts.update({str(k): str(v) for k, v in (raw.get('fonts') or {}).items()})
        latin = {str(k): str(v) for k, v in (raw.get('fontsLatin') or {}).items()}
        scale = raw.get('type_scale') or DEFAULT_DNA['type_scale']
        scale = [int(round(float(v))) for v in scale if float(v) > 0] or list(DEFAULT_DNA['type_scale'])
        background = str(raw.get('background') or palette.get('ink') or DEFAULT_DNA['background'])
        foreground = str(raw.get('foreground') or palette.get('paper') or DEFAULT_DNA['foreground'])
        if not raw.get('foreground') and background.lower() in (
                str(palette.get('paper', '')).lower(),):
            # a paper-led deck must not default to paper-coloured type
            foreground = str(palette.get('ink') or DEFAULT_DNA['foreground'])
        elif not raw.get('foreground') and background.lower() not in (
                str(palette.get('ink', '')).lower(),):
            # any other surface: pick whichever of ink/paper reads on it
            from .common import contrast_ratio

            ink = str(palette.get('ink') or '#000000')
            paper = str(palette.get('paper') or '#FFFFFF')
            foreground = ink if contrast_ratio(ink, background) >= contrast_ratio(
                paper, background) else paper
        return Dna(
            palette=palette,
            background=background,
            foreground=foreground,
            fonts=fonts,
            type_scale=sorted(scale, reverse=True),
            radius=float(raw.get('radius') or 0),
            grain=float(raw.get('grain') if raw.get('grain') is not None else 0.05),
            lattin=latin,
            art=dict(raw.get('art') or {}),
            raw=raw,
        )

    def color(self, name: str, fallback: str = '#FFFFFF') -> str:
        if not isinstance(name, str):
            return fallback
        if name.startswith('#') or (len(name) in (6, 8) and all(c in '0123456789abcdefABCDEF' for c in name)):
            return name if name.startswith('#') else '#' + name
        # ``foreground`` / ``background`` / ``surface`` are DNA *attributes*, not
        # palette entries. Resolving them through the palette alone silently returns
        # the name itself, which then reaches DrawingML as an invalid hex literal and
        # renders as the theme blue — so they are answered here, explicitly.
        if name == 'foreground':
            return self.foreground
        if name == 'background':
            return self.background
        return self.palette.get(name, fallback)

    def font(self, role: str) -> str:
        return self.fonts.get(role) or self.fonts.get('body') or 'MiSans'

    def step(self, index: int) -> int:
        if not self.type_scale:
            return 24
        return self.type_scale[min(index, len(self.type_scale) - 1)]


# ---------------------------------------------------------------- helpers ---

def _num(value, default=None):
    if value is None or isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _box(raw: dict) -> tuple[float, float, float, float] | None:
    if not isinstance(raw, dict):
        return None
    x, y = _num(raw.get('x')), _num(raw.get('y'))
    w, h = _num(raw.get('w')), _num(raw.get('h'))
    if None in (x, y, w, h):
        return None
    return x, y, w, h


# -------------------------------------------------------------- elements ---

@dataclass
class Element:
    kind: str
    index: int
    raw: dict[str, Any]
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    rotation: float = 0.0
    opacity: float = 100.0
    name: str = ''
    allow_overlap: bool = False
    decorative: bool = False
    children: list['Element'] = field(default_factory=list)

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0

    @property
    def area(self) -> float:
        return max(0.0, self.w) * max(0.0, self.h)

    def label(self) -> str:
        return self.name or f'{self.kind}#{self.index + 1}'

    def bounds(self) -> tuple[float, float, float, float]:
        """The box this element *inks*: its rotated extent, not its authored one.

        PowerPoint rotates a shape about its centre, so a 240×60 label at 90° occupies a
        60×240 area. Every consumer of `bounds()` — `text-collision`, `rule-crosses-text`,
        `layout.analyse`'s out-of-canvas and safe-area tests — is asking "where is the ink",
        and answering with the unrotated box is right for exactly one angle.

        The extent comes from `rotatedBox` when the emitter supplied one (see
        `typeart.rotated_element`), and is computed from `rotation` otherwise, so a
        hand-authored layer that only sets an angle is still measured correctly.
        """
        box = self.raw.get('rotatedBox')
        if isinstance(box, (list, tuple)) and len(box) >= 4:
            return (float(box[0]), float(box[1]),
                    float(box[0]) + float(box[2]), float(box[1]) + float(box[3]))
        angle = float(self.rotation or 0.0)
        if abs(angle) < 0.5:
            return self.x, self.y, self.x + self.w, self.y + self.h
        from .typeart import rotated_extent
        ew, eh = rotated_extent(self.w, self.h, angle)
        cx, cy = self.cx, self.cy
        return cx - ew / 2.0, cy - eh / 2.0, cx + ew / 2.0, cy + eh / 2.0


# ----------------------------------------------------------------- pages ---

@dataclass
class Page:
    index: int
    raw: dict[str, Any]
    id: str = ''
    role: str = 'statement'
    notes: str = ''
    intent: dict[str, Any] = field(default_factory=dict)
    background: dict[str, Any] = field(default_factory=dict)
    elements: list[Element] = field(default_factory=list)
    transition: str = ''
    density: str = 'B'
    covers: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    title: str = ''
    points: list[str] = field(default_factory=list)
    # What a figure's own four-step check concluded, kept on the page so the audit
    # can report it without re-deriving the proposal. Empty on pages with no figure.
    figure_findings: list[dict] = field(default_factory=list)
    # 逐元素入场：`[{target, effect, at, duration}]`，写在各层的 `enter` 上。
    #
    # **为什么是元素级、不是页级。** 页级 `transition` 引擎一直支持（切页），但它说的是
    # "这一页怎么换上来"，讲的时候读者看不到内容怎么长出来。一页真正在讲的话，是它的
    # 东西按什么顺序出现——先落坐标，再落关系，最后落那句话。
    #
    # **顺序默认由 y 坐标决定，不用手写。** 手写一个时间轴等于让作者替读者决定节奏，
    # 而那件事读者自己是会看的；工具只做一件它做得到的事：按页面上从上到下的次序排。
    # 作者要改就写 `at`，不写就按位置。这不是"默认版式"——默认版式决定长什么样，
    # 这个只决定已经画好的东西按什么顺序被看见。
    enter_spec: list[dict] = field(default_factory=list)
    # 作者声明过要动画、但这台机器上没法验证时留下的记录，`{element, why}`。
    enter_unchecked: list[dict] = field(default_factory=list)
    # Which declared sizes this page left the floor with, `{element, from, to}`.
    #
    # `voice.settle_raw` returns a `changes` list and says why in its own docstring:
    # "which size, on which element, was raised from what to what is a claim that should
    # be auditable, not a silent normalisation". Until 2026-12-02 `_settle_sizes` threw it
    # away (`settled, _changes = settle_raw(…)`), so the claim was never made.
    #
    # **That is the mechanism behind 实验7's collapsed type scale**, measured rather than
    # theorised: the author wrote 10 / 11 / 12 / 13 / 15 for one page's small text, declared
    # no `voiceRegister`, and the floor delivered 14 / 14 / 14 / 14 / 15. Five steps became
    # two, and the report said nothing — while the skill tells authors that making the
    # footnote *really* small is the cheap way to widen the type span.
    size_floor_changes: list[dict] = field(default_factory=list)

    def label(self) -> str:
        return self.id or f'page {self.index + 1}'

    @property
    def density_label(self) -> str:
        return DENSITY_LABEL.get(self.density, '')


@dataclass
class Spec:
    dna: Dna
    pages: list[Page]
    title: str = ''
    subtitle: str = ''
    raw: dict[str, Any] = field(default_factory=dict)
    base_dir: str = ''
    # The content graph the deck claims to be a rendering of. A page may compile a
    # figure from it, and nothing else in the engine needs it: composition is still
    # driven by the spec alone. It is attached here because a figure's values are
    # *evidential* — they come from the graph, not from the deck — and the build
    # must be able to reach them without a second file path threaded through.
    graph: Any = None
    figure_findings: list[dict] = field(default_factory=list)
    # Which `deck.dna` keys the engine replaced with the voice it derived, and what the
    # author had written. **`load_spec` overwrites `deck` on line 2008, so by the time
    # anything downstream looks, the author's declaration is gone.** `identity.dna_of`
    # deliberately lets the voice win every semantic slot, and that direction is right —
    # but it means "I declared MiSans and the renderer used Source Han Sans" is invisible,
    # and the `font-not-installed` criterion then charges the author for the engine's own
    # substitution. This field is the record that makes the substitution reportable.
    dna_overridden: dict[str, Any] = field(default_factory=dict)
    # `{role: {asked, used}}`: families the derived voice asked for and this machine could
    # not draw, swapped at selection time by `identity._usable_fonts`. Reported by
    # `audit._check_dna_overridden` so the author is told about a substitution the engine
    # made on their behalf — and is never blamed for it via `font-not-installed`.
    font_substituted: dict[str, Any] = field(default_factory=dict)
    # Colours the legibility pass replaced, one row per (page, element):
    # `{page, element, field, from, to, surface, ratio, floor, why}`.
    #
    # **This is the same debt `dna_overridden` paid, one level down.** The pass exists for
    # a good reason — type that cannot be seen is not a colour choice — and its direction
    # is right. But until 2026-08 it changed what the author wrote *and said nothing*, and
    # that collides head-on with this engine's own rule that a colour the author measured
    # is authoritative (`test_palette_authority` guards the other direction of it).
    #
    # Measured on the 12-page 社区治理 deck: five cover layers declared `onDeep` on a
    # photographed dark ground, no layer carried `onFill`, so this pass read `paper` as
    # their surface, computed 1.6:1, and repainted every one of them near-black. The cover
    # came back with its title invisible against the photograph and **not one finding
    # mentioned it** — the report said `pass`. The author's fix was to declare `onFill`
    # with the real ground; finding that out required reading this file.
    #
    # A repair the author cannot see is indistinguishable from a bug they cannot fix.
    colour_repaired: list[dict[str, Any]] = field(default_factory=list)

    def page(self, page_id: str) -> Page | None:
        for page in self.pages:
            if page.id == page_id:
                return page
        return None


def _norm_element(raw: dict, index: int, base_dir: str, problems: list[str],
                  path: str) -> Element | None:
    if not isinstance(raw, dict):
        problems.append(f'{path}: element must be an object')
        return None
    kind = str(raw.get('kind') or raw.get('type') or '').strip().lower()
    if kind not in ELEMENT_KINDS:
        problems.append(f'{path}.kind: unknown kind "{kind}" (one of {sorted(ELEMENT_KINDS)})')
        return None
    # A text box's height is arithmetic, not a decision: size × lineHeight × 1.204 × lines
    # (1.204 is the font's line-box factor, measured once). Requiring the author to do that
    # 300 times by hand is exactly how two headline lines end up overlapping by 11px, and
    # every such slip costs a full render round to discover. Derive it here, once, so the
    # box, the audit and the renderer all read the same number.
    if kind == 'text' and raw.get('h') is None:
        size = _num(raw.get('size'))
        if size and size > 0:
            lh = _num(raw.get('lineHeight'), 1.2) or 1.2
            declared = _num(raw.get('lines'))
            if declared and declared > 0:
                lines = int(declared)
            else:
                text = raw.get('text')
                lines = (text.count('\n') + 1) if isinstance(text, str) else 1
            raw['h'] = round(size * lh * 1.204 * lines, 2)
    box = _box(raw)
    if box is None and kind != 'spacer':
        problems.append(f'{path}: needs numeric x, y, w, h')
        return None
    x, y, w, h = box or (0, 0, 0, 0)
    if w < 0 or h < 0:
        problems.append(f'{path}: w and h must be >= 0')
    element = Element(
        kind=kind,
        index=index,
        raw=raw,
        x=x, y=y, w=w, h=h,
        rotation=_num(raw.get('rotation'), 0.0) or 0.0,
        opacity=_num(raw.get('opacity'), 100.0) or 0.0,
        name=str(raw.get('name') or ''),
        allow_overlap=bool(raw.get('allowOverlap')),
        decorative=bool(raw.get('decorative')),
    )
    if kind == 'text':
        text = raw.get('text')
        runs = raw.get('runs')
        if not text and not runs:
            problems.append(f'{path}: a text element needs "text" or "runs"')
        size = _num(raw.get('size'))
        if size is None:
            problems.append(f'{path}.size: text needs an explicit size')
        if kind == 'text' and _num(raw.get('size')) is not None and _num(raw.get('size')) <= 0:
            problems.append(f'{path}.size: must be > 0')
    if kind == 'image':
        src = raw.get('src') or raw.get('path')
        if not src:
            problems.append(f'{path}.src: image needs a source path')
        else:
            candidate = str(src)
            if not os.path.isabs(candidate):
                candidate = os.path.normpath(os.path.join(base_dir, candidate))
            if not os.path.exists(candidate):
                problems.append(f'{path}.src: file not found: {candidate}')
            element.raw = dict(raw)
            element.raw['_resolved_src'] = candidate
    if kind == 'path':
        commands = raw.get('commands')
        if not isinstance(commands, list) or not commands:
            problems.append(f'{path}.commands: a path needs a list of commands')
    if kind == 'polygon':
        points = raw.get('points')
        if not isinstance(points, list) or len(points) < 3:
            problems.append(f'{path}.points: a polygon needs at least 3 points')
    if kind == 'group':
        # **`enter` 写在组内子层上必须当场拒绝。** 一个 group 落成一个形状，
        # `p:timing` 指不到它里面的层；照收的话作者以为动画写上了，播的时候没有，
        # 而工具一句话都不说。检查放在这里，因为子层只在 `_norm_element` 里被遍历。
        if raw.get('enter') not in (None, '', False):
            problems.append(
                f'{path}.enter: 「{raw.get("name") or "group"}」是一个整体，'
                '里面的层没法各自计时。把 enter 写在组外的层上，或者改写这一层的 enter')
        kids = raw.get('children')
        if not isinstance(kids, list) or not kids:
            problems.append(f'{path}.children: a group needs a non-empty children list')
        else:
            for kid_index, kid in enumerate(kids):
                if isinstance(kid, dict) and kid.get('enter') not in (None, '', False):
                    problems.append(
                        f'{path}.children[{kid_index}].enter: 组内的层没法单独计时'
                        '（整组在页上是一个形状）。把这一层移出组，才能给它写 enter')
                child = _norm_element(kid, kid_index, base_dir, problems,
                                      f'{path}.children[{kid_index}]')
                if child is not None:
                    element.children.append(child)
    if kind == 'data':
        if not isinstance(raw.get('data'), dict):
            problems.append(f'{path}.data: data visualisation needs a "data" object')
        if not raw.get('variant'):
            problems.append(f'{path}.variant: data visualisation needs a variant')
    return element


def _norm_page(raw: dict, index: int, base_dir: str, problems: list[str]) -> Page | None:
    path = f'slides[{index}]'
    if not isinstance(raw, dict):
        problems.append(f'{path}: must be an object')
        return None
    role = str(raw.get('role') or 'statement').strip().lower()
    if role not in PAGE_ROLES:
        problems.append(f'{path}.role: unknown role "{role}" (one of {sorted(PAGE_ROLES)})')
    density = str(raw.get('density') or ROLE_DENSITY.get(role, 'B')).strip().upper()
    if density not in DENSITY_TYPES:
        problems.append(f'{path}.density: must be one of {sorted(DENSITY_TYPES)}, got "{density}"')
        density = ROLE_DENSITY.get(role, 'B')
    layers = raw.get('layers') or raw.get('elements') or []
    if not isinstance(layers, list):
        problems.append(f'{path}.layers: must be a list')
        layers = []
    if not layers and not raw.get('composition'):
        problems.append(f'{path}.layers: a page needs at least one element '
                        '(or a "composition" declaration)')
    covers = raw.get('covers') or []
    if not isinstance(covers, list):
        problems.append(f'{path}.covers: must be a list of content node ids')
        covers = []
    sources = raw.get('sources') or []
    if not isinstance(sources, list):
        problems.append(f'{path}.sources: must be a list of source ids')
        sources = []
    points = raw.get('points') or []
    if not isinstance(points, list):
        problems.append(f'{path}.points: must be a list of claim strings')
        points = []
    page = Page(
        index=index,
        raw=raw,
        id=str(raw.get('id') or f'p{index + 1:02d}'),
        role=role if role in PAGE_ROLES else 'statement',
        notes=str(raw.get('notes') or ''),
        intent=dict(raw.get('intent') or {}),
        background=dict(raw.get('background') or {}),
        transition=str(raw.get('transition') or ''),
        density=density,
        covers=[str(item) for item in covers],
        sources=[str(item) for item in sources],
        title=str(raw.get('title') or ''),
        points=[str(item) for item in points],
    )
    # 逐元素入场：作者写在各层 `enter` 上的，收成一页一份。
    #
    # 三种写法，都能用：
    #   "enter": "rise"                       —— 这一层用 rise
    #   "enter": {"effect": "rise", "at": 2}   —— 指定次序
    #   "enter": {"effect": "none"}            —— 明确说这一层不参与
    #
    # **只收不排。** 排序在 builder 里做（要读 y 坐标），schema 只负责把写法记下来，
    # 因为错写一个效果名应该在落坐标之前就被拒，而不是等到渲染时静默跳过。
    #
    # **组内的子层明确拒绝。** 一个 `group` 落成一个形状，`p:timing` 指不到它里面的层；
    # 子层的 `enter` 如果照收，作者以为写上了，播的时候没有——那是最坏的一种失败。
    # 这一条实测撞出来的：夹具里给组内文字写了 `enter: "rise"`，`enter_spec` 里记了它，
    # 但 builder 找不到形状，于是整条被跳过，而当时什么话都没说。
    for layer_index, layer in enumerate(layers):
        if not isinstance(layer, dict):
            continue
        raw_enter = layer.get('enter')
        if raw_enter in (None, '', False):
            continue
        name = str(layer.get('name') or f'{layer.get("kind", "layer")}#{layer_index + 1}')
        # group / data 的 `enter` 已经在 `_norm_element` 里拒掉了（见那里的注释）。
        if isinstance(raw_enter, str):
            effect, at = raw_enter, None
        elif isinstance(raw_enter, dict):
            effect = str(raw_enter.get('effect') or '')
            at = raw_enter.get('at')
        else:
            problems.append(f'{path}.layers[{layer_index}].enter: '
                            'must be an effect name or {"effect": …, "at": …}')
            continue
        if effect and effect not in ENTER_EFFECTS:
            problems.append(
                f'{path}.layers[{layer_index}].enter: unknown effect "{effect}" '
                f'(one of {sorted(ENTER_EFFECTS)})')
            continue
        if at is not None:
            try:
                at = int(at)
            except (TypeError, ValueError):
                problems.append(f'{path}.layers[{layer_index}].enter.at: must be an integer')
                at = None
        if effect and effect != 'none':
            page.enter_spec.append({'element': name, 'effect': effect,
                                    'at': at, 'index': layer_index})
    for layer_index, layer in enumerate(layers):
        element = _norm_element(layer, layer_index, base_dir, problems,
                                f'{path}.layers[{layer_index}]')
        if element is not None:
            page.elements.append(element)
    return page


FURNITURE_BAND = 80.0


def furniture_band_of(page: Page) -> float:
    """How much of the page's foot its own furniture occupies, in design px.

    **Why the composition frame has to know this without being told.** `compose._content_box`
    reserves a footer band only when the page declares `"footerBand"`, and the reason was
    sound when it was added: a page whose blocks were measured against the old box does not
    become correct when it is handed sixty points less, it becomes cramped — measured as
    `text-collision 14 → 18` across the whole deck in R12.

    What that left undone is the page that carries furniture and declares no band. The
    strategy computes its frame down to 686, the page's own source line sits at 678, and
    `_settle_furniture` then lifts that source line to clear the over-scan band — straight
    into the last row of the figure's captions. Measured on `technical-mechanism p05-cost`:
    footer 678 → 636.7, folio 678 → 618.7, and `cost-ridge-body-01/02` printed 3.6pt into
    the folio. The page was never crowded; it was laid out over furniture it had already
    placed.

    So the band is derived from the page's own declared layers: the topmost of the layers
    that live in the foot band and are named as page matter, measured from the canvas foot.
    A page with no such layer gets 0.0 and composes exactly as before, which is what keeps
    this from being a deck-wide re-layout.
    """
    tokens = ('footer', 'folio', 'source', 'sources', 'credit', 'footnote',
              'runninghead', 'pageno', 'pagenumber')
    top = None
    for layer in page.raw.get('layers') or []:
        if not isinstance(layer, dict):
            continue
        name = str(layer.get('name') or '').lower()
        if not any(token in name for token in tokens):
            continue
        try:
            y = float(layer.get('y') or 0.0)
            height = float(layer.get('h') or 0.0)
        except (TypeError, ValueError):
            continue
        if y + height < CANVAS_H - FURNITURE_BAND - 1.0:
            continue
        top = y if top is None else min(top, y)
    if top is None:
        return 0.0
    return max(0.0, min(FURNITURE_BAND, CANVAS_H - top))

# How many line advances a bottom-band element may occupy and still be furniture.
# Two is the bound: a source line wraps to two lines of credits on the widest pages, and
# a folio is one. A block that needs three is content that ends low, not page matter.
FURNITURE_MAX_LINES = 2.6

# A name that only *contains* a furniture word (`blk-caption`, `block-source`) is a
# hint too, but it has to be a whole token: substring matching on `note` would
# catch `notebook`. These are the tokens a furniture role can be spelled with.
_FURNITURE_ROLES = ('source', 'sources', 'credit', 'credits', 'folio', 'footnote',
                    'caption', 'legend', 'note', 'provenance', 'citation',
                    'attribution', 'footer')


def _in_bottom_band(element: 'Element', limit: float, measured: float = 0.0) -> bool:
    """Does this element reach into the band where page furniture lives?

    Uses the measured block height when the caller has one, because the declared
    `h` is the author's box and the band is about ink: p15's source line declared
    14.63 and drew 29.26.
    """
    bottom = element.y + max(measured, element.h)
    return bottom > limit - FURNITURE_BAND


def _is_furniture(element: 'Element', limit: float, measured: float = 0.0, dna=None) -> bool:
    """Is this element page furniture, judged by role rather than by name?

    Round 10 settled the safe area for anything called `footer` or `folio`, and the
    deck immediately produced a counter-example: p15's source line is named
    `blk-caption`, sits at the bottom of the page, credits five institutions, and
    rendered 19px past the over-scan band. It was not settled, because its name did
    not match. A name is what an author typed; the band and the function are what
    the page *is*.

    Three tests, in order:

    * **Not decoration.** A rule, a scrim or a bleed ground may sit at the bottom
      edge on purpose; furniture is text that has to stay legible.
    * **In the bottom band.** A caption under a figure in the middle of the page is
      not furniture and must not be moved. Position is the first filter precisely
      because it is not negotiable: furniture is the matter that credits the page
      rather than arguing on it, and credits live at the bottom.
    * **Carries a furniture function** — a declared `role`/`furniture` flag, a name
      token, or the conventional footer/folio names.

    A `bleed` declaration still exempts, literally: the author who says "this runs
    off the page" means it. Note that this filter deliberately does *not* consult
    `allowEdge`, for the round-10 reason — if the repair honours the audit's
    exemption, the exemption can never be measured.
    """
    if element.kind not in ('text', 'number'):
        return False
    if element.decorative:
        return False
    if element.raw.get('bleed'):
        return False
    if not _in_bottom_band(element, limit, measured):
        return False

    # **A paragraph is not furniture, however low it sits.** The band test is a
    # position, and a composed page legitimately puts its last block near the foot: p09's
    # third column ends with a two-line body at y=548 whose bottom is 698, inside the
    # 80-point band. The name test then said "no" and `_settle_furniture` moved it anyway
    # — 38 points up, so it printed *through* the hairline authored above it and
    # `rule-crosses-text` fired on a page whose composition was correct.
    #
    # Furniture is short by nature: a folio is seven characters, a source line is one
    # to three lines of credits. Two lines at body size is the upper bound, so anything
    # that measures more than `FURNITURE_MAX_LINES` line advances is content that
    # happens to end low.
    if measured > 0:
        from .measure import line_height

        size = float(element.raw.get('size') or 12.0)
        family = str(element.raw.get('font') or 'body')
        family = dna.font(family) if family in dna.fonts else family
        if measured > line_height(family, size) * FURNITURE_MAX_LINES:
            return False

    declared = str(element.raw.get('role') or element.raw.get('furniture') or '').lower()
    if declared in ('true', '1', 'yes', 'furniture'):
        return True
    if declared in _FURNITURE_ROLES:
        return True

    name = str(element.name or '').lower().replace('_', '-')
    if name in _FURNITURE_ROLES:
        return True
    tokens = [t for t in name.split('-') if t]
    return any(token in _FURNITURE_ROLES for token in tokens)


def _settle_furniture(page: Page, dna) -> None:
    """Put the page furniture inside the safe area, wherever the spec asked for it.

    Furniture — the source line and the folio — is page matter, not composition: it
    belongs to the page whoever draws the figure, and its position is a technical
    requirement rather than a design decision. Authors were each choosing a y: this
    deck shipped 682 on nine pages and 676 on the rest, and every one of the 682s was
    reported as ``near-page-edge`` because a 20px over-scan band eats the bottom of a
    projector image. Ten minor findings across seventeen pages, all of the same
    mechanical cause, all "fixed" one page at a time in an earlier round.

    Fixing it per page is the wrong layer. The rule is arithmetic — a bottom-anchored
    element of height ``h`` needs ``y <= CANVAS_H - EDGE_CUT - h`` — and arithmetic
    belongs in the engine. An author who wants a deliberate over-bleed still has
    ``allowEdge`` / ``bleed``; the default stops being a defect.

    Only the *bottom* edge is settled. Horizontal placement is a design decision
    (left-aligned source line, right-aligned folio) and every page already agrees on
    it; vertical placement is physics.
    """
    limit = CANVAS_H - EDGE_CUT
    for element in page.elements:
        # Role, not name — see `_is_furniture`. The name is only one of its inputs.
        held = float(element.h)
        if element.kind == 'text':
            from .typography import measure_text as _measure

            held = float(_measure(element.raw, dna, element.w, max(element.h, 8.0))
                         .get('height') or element.h)
        measured = max(held, element.h)
        if not _is_furniture(element, limit, measured, dna):
            continue
        # `allowEdge` is *not* consulted here, and that is deliberate. The audit's
        # `near-page-edge` check does consult it — an author who declares "this edge is
        # intentional" is excused — but a folio at y=682 has nothing intentional about
        # it: it is the default the page happened to inherit. Honouring the flag here
        # would leave the folio exactly where the finding fires, and the round's whole
        # point is that furniture position is arithmetic, not taste. An author who
        # truly wants a folio in the over-scan band can still say so with `bleed`,
        # which means what it says.
        #
        # The box that has to clear the band is the one the *renderer* uses, and for a
        # text element that is the measured height, not the declared one. A folio
        # declared at h=20 with 11pt mono type measures 22 — one line advance plus the
        # 2pt of slack `one_line` adds — so a settle that trusted the declaration put
        # its real bottom at 702 while reporting 700, and the audit then found the
        # folio 2pt inside the over-scan band on four pages. Measuring is the whole
        # point of this engine; it applies to furniture too.
        bottom = element.y + measured
        needed = bottom > limit + 0.5
        if needed:
            shift = bottom - limit
            element.y = round(max(EDGE_CUT, element.y - shift), 2)
            element.raw['y'] = element.y
        # **A furniture element must never be inked through the paragraph above it.**
        #
        # This runs whether or not the element moved. Two distinct defects share this
        # one cause and are worth separating, because only the first is caused by the
        # settle itself:
        #
        #   * p15's source line was lifted from 705.83 to 700 — 5.8px — and landed on
        #     the last row of `blk-body` (bottom 682.21). The page showed two sentences
        #     set into each other while every check the round added was satisfied: it
        #     was inside the band, no line opened with `，`, each line measured right.
        #   * the very same page, with the source line authored at a legal 670.74, was
        #     *already* overlapping `blk-body` before anything moved.
        #
        # So the relation is checked, not the movement. `_clear_above` lifts only the
        # one paragraph that is actually in the way, one increment at a time, and stops:
        # see its own note for why a cascade broke p02 and p08.
        # **Only elements that live in the bottom band.** The relation being repaired
        # is furniture-to-paragraph, and furniture is defined by living at the foot of
        # the page. Without this guard the pass also "tidied" p02 (`blk-body` over
        # `blk-index`, both mid-page) and p08 (`blk-label` over its own `blk-body`) —
        # rendering three new blockers on pages whose compositions were fine, because a
        # mid-page stack can be tightened by the strategy on purpose and lifting one of
        # its members lands it on the next. Those are the composition's decisions and
        # the audit already reports them.
        # **A furniture element must never be inked through the paragraph above it.**
        #
        # This runs whether or not the element moved. Two distinct defects share this
        # one cause, and only the first is caused by the settle itself:
        #
        #   * p15's source line was lifted from 705.83 to 700 — 5.8px — and landed on
        #     the last row of `blk-body` (bottom 682.21). The page showed two sentences
        #     set into each other while every check the round added was satisfied: it
        #     was inside the band, no line opened with `，`, each line measured right.
        #   * with the source line authored at a legal 670.74 it was *already*
        #     overlapping `blk-body` before anything moved.
        #
        # `_clear_above` is deliberately narrow — see its own note for why a cascade
        # broke p02 and p08 — and it refuses to touch a collision between furniture and
        # a *composition* block, because the composition's stack is the strategy's
        # business. p02 is that case.
        _clear_above(page, element, dna)
        _align_furniture_x(page, element, dna)


def _align_furniture_x(page: Page, element: 'Element', dna) -> None:
    """Put page furniture on the page's own left edge, which is its composition margin.

    **The defect this closes, and why it is arithmetic rather than taste.**
    `_settle_furniture` names its jurisdiction as the *bottom* of the page and says
    horizontal placement is a design decision. That was true when every page was authored
    by the same hand at marginX=64. Once pages declare their own margin — and the fixture
    has five different values, 56/58/60/64 and the 72 of two blind decks — the furniture no
    longer lines up with the column above it: `p06b` puts its content at x=56 and its source
    line at 64, `p08` at 56 against 64, and the audit reported an 8px near-misalignment on
    both. Eight points is not an optical indent; it is two systems.

    So this is the same rule `_settle_furniture` already applies vertically, on the other
    axis: **furniture follows the page's composition margin.** `params.marginX` is read from
    the page's own raw declaration, which is what the strategy used, so the numbers agree by
    construction rather than by an author remembering. Only the *left* edge is touched: a
    right-aligned folio keeps its box width and its `align: right`, so it stays on the right
    margin, and a full-width source line keeps its measure.

    A page that declares no marginX (`p03`, `p10`, `p11`, `p15`) gets the engine default,
    which is what its content already used.
    """
    params = (page.raw.get('composition') or {})
    margin = params.get('marginX')
    if margin is None:
        margin = 64.0
    try:
        target = float(margin)
    except (TypeError, ValueError):
        return
    # Only bottom-band furniture, and only when the difference is a misalignment rather
    # than a deliberate optical inset: an author who wants the source line 4px inside the
    # column is within `layout.OPTICAL_INDENTS`, and the criterion accepts it. A large
    # difference is a different anchor (a centred line, a right-set folio) and is left alone.
    shift = target - element.x
    if abs(shift) <= 0.5 or abs(shift) > 24.0:
        return
    element.x = round(target, 2)
    element.raw['x'] = element.x


def _clear_above(page: Page, element: 'Element', dna) -> None:
    """Make sure a settled furniture element does not print over what is above it.

    This runs on *every* furniture element, not only on the ones that moved. A source
    line authored at y=670.74 was already at its legal bottom the moment the table
    allowed it — but `blk-body` above it reached 682.21, so the two were printed into
    each other and nothing had moved to cause it. Checking only the moved ones would
    have left that case in place while reporting the pass as clean.

    **The furniture yields before the prose does, when the prose is longer than a
    furniture line.** A folio is twenty points of page number; a paragraph that runs into
    it is two hundred points of argument. Lifting the paragraph to clear the folio is
    choosing the reader's loss, and on `p09` that is exactly what happened: a 149-point
    body block was pulled 38 points up, which printed it over the hairline authored above
    it and turned `rule-crosses-text` into a blocker on a page whose composition was
    correct.

    So the order is: if the thing below is furniture and the thing above is *not* (it is
    content), the furniture moves down to the edge of the safe band and the content stays
    where the composition put it. Only when both are furniture — or when the furniture
    already sits on the band — is the paragraph lifted, which is the p15 case this
    function was written for.
    """
    from .typography import measure_text as _measure

    def ink(item):
        height = float(item.h)
        if item.kind == 'text':
            height = float(_measure(item.raw, dna, item.w, max(item.h, 8.0))
                           .get('height') or item.h)
        return item.y, item.y + max(height, float(item.h))

    guard = 0
    while guard < 2:
        guard += 1
        top, _bottom = ink(element)
        best = None
        for other in page.elements:
            if other is element or other.decorative:
                continue
            if other.kind not in ('text', 'number'):
                continue
            if other.raw.get('bleed'):
                continue
            # **Only the paragraph immediately above.** The first version moved every
            # element whose ink the furniture had entered, cascade included, and the
            # audit immediately reported four new collisions elsewhere on the deck:
            # `blk-body` on p02 landed on `blk-index`, `blk-label` on p08 landed on its
            # own `blk-body`. Those elements are a *stack* whose spacing the composition
            # strategy computed; shifting one member up by an arbitrary amount breaks
            # the stack, and the stack is not furniture's business.
            #
            # So the repair is narrow: find the single element that overlaps the
            # furniture most, lift it by exactly the overlap, and stop. Anything that
            # cannot be fixed that way is left for the criterion to report, which is
            # honest — the audit sees it and the next round knows about it.
            o_top, o_bottom = ink(other)
            if o_bottom <= top + 0.5:
                continue
            if o_top >= _bottom:
                continue
            # **Never touch a composed block.** A block emitted by the page's
            # composition carries a `columnFrame` stamped by `_stamp_columns`, and its
            # position is the output of that strategy's own stacking. p02's
            # `blk-index` is one of those: the `field` strategy placed it and measured
            # it, and the only thing the furniture pass should do with it is stay out
            # of its way. Lifting it broke the column's rhythm and produced the very
            # overlap the audit then reported.
            if other.raw.get('columnFrame') or other.raw.get('columnIndex') is not None:
                continue
            # **And never touch a display-scale line.** p14's `chain`
            # (`便宜 → 普及 → 耗电 → 重构劳动`) is set at 21px beside a numeral stack; it
            # is a headline-sized object with a hand-placed baseline, and moving it up
            # by ten pixels to clear a caption put it *through* the caption instead —
            # the page then showed the chain printed across the last row of the notes
            # above it. A line that big is composed, not stacked.
            if max(float(other.raw.get('size') or 0.0),
                   *[float(run.get('size') or 0.0)
                     for group in (other.raw.get('runs') or [])
                     for run in (group if isinstance(group, list) else [group])
                     if isinstance(run, dict)] or [0.0]) >= 19.0:
                continue
            if best is None or o_top > best[1]:
                best = (other, o_top, o_bottom - top)
        if best is None:
            return
        # **Only correct a genuine overlap.** The audit measures line *boxes*, which
        # carry the descender allowance inside `LINE_ADVANCE_EM`; PowerPoint reports the
        # ink. On p08 those differ by 4.3px — the audit saw a 1.9pt collision that the
        # renderer does not draw, and repairing it would move type the page is happy
        # with. The pass therefore only intervenes past the leading's own tolerance.
        other, _o_top, need = best
        threshold = 0.12 * max(float(other.raw.get('size') or 12.0),
                               float(element.raw.get('size') or 12.0))
        if need <= threshold:
            return
        other.y = round(other.y - need, 2)
        other.raw['y'] = other.y
    return


def _expand_composition(page: Page, dna, base_dir: str, problems: list[str],
                        graph=None) -> None:
    """Turn ``composition`` into layers, keeping any hand-placed ones on top."""
    block = page.raw.get('composition')
    if block is None:
        return
    if not isinstance(block, dict):
        problems.append(f'{page.label()}.composition: must be an object')
        return
    from .compose import compose, STRATEGIES, encode_records

    strategy = str(block.get('strategy') or 'field').strip().lower()
    if strategy not in STRATEGIES:
        problems.append(f'{page.label()}.composition.strategy: unknown "{strategy}" '
                        f'(one of {sorted(STRATEGIES)})')
        return
    path = f'{page.label()}.composition'
    _check_blocks(block, dna, problems, path)
    # **A page is composed against its own furniture band, and only if it needs to be.**
    #
    # See `furniture_band_of`. The reservation is applied in a *second* pass and only when
    # the first pass's own ink proves it was needed: composing every page against a smaller
    # frame re-laid out pages that were already correct, and the measurement was blunt —
    # `technical-mechanism` went from 1 blocker to 5 in one build. So the question is asked
    # arithmetically instead of pre-emptively:
    #
    #     compose as declared → where does the ink actually end?
    #     if it ends inside the furniture band, compose again with the band reserved.
    #
    # A page that already clears its furniture is byte-identical to the single pass, which
    # is the property that makes this a repair rather than a deck-wide re-layout. The
    # second pass is deterministic for the same reason every strategy is: the band is a
    # number, not a measurement of the first pass.
    band = furniture_band_of(page)
    if band > 0 and 'footerBand' not in block:
        probe = {}
        try:
            probe, _probe_findings = compose(block, dna, _page_surface(page, dna),
                                             graph=graph, page_id=page.label())
        except Exception:                       # noqa: BLE001 — the real call reports it
            probe = {}
        from .fill import ink_span
        span = ink_span(probe) if probe else None
        floor = CANVAS_H - band
        if span is not None and span[1] > floor + 0.5:
            block = {**block, 'footerBand': round(band, 1)}
    try:
        surface = _page_surface(page, dna)
        generated, findings = compose(block, dna, surface, graph=graph,
                                      page_id=page.label())
    except Exception as error:  # a malformed block is a spec problem, not a crash
        problems.append(f'{path}: could not compose ({error})')
        return
    page.figure_findings = list(findings or [])
    page.raw['figureFindings'] = page.figure_findings
    # **What the encoding search chose on this page, copied before the next page clears
    # it.** `内核-编码搜索-v1.md §3` requires the record to reach `content-report.json`, and
    # `preserve` reads it to check that the page drew the encoding it declared. Copied here
    # for the same reason `figure_findings` is: `compose` clears its module state at the
    # start of the next page.
    page.raw['encodingRecords'] = encode_records()
    # **A declared full-bleed background stays behind the composed page.**
    #
    # `_expand_composition` prepends the strategy's layers to the page's own, which is right for
    # ordinary hand-placed layers (a page's own caption belongs on top of what the strategy
    # drew). It is wrong for a *background*: R21 places a generated photograph as a decorative
    # full-bleed image on the page, and prepending the composition put the strategy's headline
    # under the photograph — measured on `fifth-subject`'s closing page, which rendered as an
    # empty left column with a picture beside it.
    #
    # The rule is structural and needs no name: a layer that is `decorative`, declares `bleed`,
    # and covers at least half the canvas is a ground, not content. Those are moved to the front
    # of the tree (in their declared order), so a photograph, a colour field and a veil all stay
    # behind whatever the strategy composes on top of them.
    def _is_background(layer) -> bool:
        if not isinstance(layer, dict):
            return False
        if not layer.get('decorative') or not layer.get('bleed'):
            return False
        try:
            area = float(layer.get('w') or 0) * float(layer.get('h') or 0)
        except (TypeError, ValueError):
            return False
        return area >= CANVAS_W * CANVAS_H * 0.5

    own = list(page.raw.get('layers') or [])
    backgrounds = [layer for layer in own if _is_background(layer)]
    rest = [layer for layer in own if not _is_background(layer)]
    page.raw['layers'] = backgrounds + list(generated) + rest
    page.elements = []
    for index, layer in enumerate(page.raw['layers']):
        element = _norm_element(layer, index, base_dir, problems,
                                f'{page.label()}.layers[{index}]')
        if element is not None:
            page.elements.append(element)


_WIDEN_GAP = 8.0


def _widen_room(page: 'Page', element: Element, side: str) -> float:
    """How far ``element`` may grow toward ``side`` before it hits something or the frame.

    **Room is what is empty, not what is left of the canvas.** An earlier version of the
    widen pass asked only `CANVAS_W - x - w` and took whatever it got. On
    `example-deck p05-inset` the floor raised a 17px `lede`, the pass grew it from 330px
    to 941px — 2.85× — and its right edge landed on 1261, straight across the three columns
    starting at x=700. Three `text-collision` blockers on a page nobody edited, and the
    release gate went red.

    So the limit is the nearest neighbour whose vertical extent overlaps this box, minus a
    gutter, and the canvas edge, whichever comes first. A layer with nothing beside it
    still grows to the frame; a layer with a column beside it grows until it touches the
    column and stops. What does not fit stays unwidened and `text-collision` reports it —
    the honest outcome, and the one the author can fix by moving something.
    """
    from .common import CANVAS_W, CANVAS_H

    ex0, ey0, ex1, ey1 = element.bounds()
    limit = CANVAS_W if side == 'right' else 0.0
    for other in getattr(page, 'elements', []) or []:
        if other is element:
            continue
        # A layer nobody can see does not block anything: transparent decoration,
        # and anything the author already declared as an overlap on purpose.
        if other.allow_overlap or other.decorative:
            continue
        try:
            if float(other.opacity) < 10.0:
                continue
        except (TypeError, ValueError):
            pass
        ox0, oy0, ox1, oy1 = other.bounds()
        # No vertical overlap, no conflict: the neighbour is above or below this line.
        if oy1 <= ey0 + 1.0 or oy0 >= ey1 - 1.0:
            continue
        if side == 'right' and ox0 >= ex1 - 1.0:
            limit = min(limit, ox0 - _WIDEN_GAP)
        elif side == 'left' and ox1 <= ex0 + 1.0:
            limit = max(limit, ox1 + _WIDEN_GAP)
    if side == 'right':
        return max(limit - ex1, 0.0)
    return max(ex0 - limit, 0.0)


def _widen_for_authored_lines(page: 'Page', element: Element, dna) -> float:
    """Grow a text box to hold the line breaks its author wrote, after the floor raised it.

    The register floor raises a declared 12px note to 14. The box stays the width the
    author measured at 12, so the line no longer fits, the renderer wraps it, and the
    second line lands inside the block underneath — a `text-collision` on a layer
    nobody moved. That is the floor manufacturing the defect it exists to prevent.

    Widening on the side the alignment leaves empty (`left` grows right, `right` grows
    left, `center` grows both ways) keeps the *ink* where the author put it. The box may
    grow only into room that is actually empty — see `_widen_room`: the neighbouring
    column and the canvas edge both stop it. What does not fit in the room that remains
    stays unwidened and the existing collision findings report it, which is the honest
    outcome and the one the author can act on.
    """
    from .common import CANVAS_W
    from .measure import text_width

    raw = element.raw
    text = str(raw.get('text') or '')
    size = float(raw.get('size') or 0.0)
    if not text or size <= 0 or isinstance(raw.get('runs'), list):
        return element.w
    family = str(raw.get('font') or dna.font('body'))
    bold = str(raw.get('weight') or '').lower() in ('bold', 'heavy', 'black')
    tracking = float(raw.get('tracking') or 0.0)
    need = 0.0
    for line in text.split('\n'):
        need = max(need, text_width(line, family, size, bold=bold, tracking_px=tracking))
    need += 6.0
    if need <= element.w:
        return element.w
    align = str(raw.get('align') or 'left').lower()
    want = need - element.w
    if align == 'right':
        grow = min(want, _widen_room(page, element, 'left'))
        if grow <= 0:
            return element.w
        element.x = round(element.x - grow, 2)
    elif align in ('center', 'centre'):
        # Symmetric growth is limited by the tighter side, twice over.
        room = min(_widen_room(page, element, 'left'), _widen_room(page, element, 'right'))
        grow = min(want, room * 2.0)
        if grow <= 0:
            return element.w
        element.x = round(element.x - grow / 2.0, 2)
    else:
        grow = min(want, _widen_room(page, element, 'right'))
        if grow <= 0:
            return element.w
    element.w = round(element.w + grow, 2)
    return element.w


def _settle_sizes(page: Page, dna) -> None:
    """Put every text size on the deck's type ladder and re-measure the box it needs.

    Both the Element and its ``raw`` are updated: the builder renders ``raw``, and the
    audit measures ``Element.h``/``raw['size']``. A pass that changed only one of them
    would make the rendered page and the measured page disagree by exactly the amount it
    "fixed", which is the failure mode this whole engine exists to remove.

    **Three things happen here, in this order, and nothing else.**

    1. **The register floor** (`voice.settle_raw`): prose to 16px, notes to 14px,
       furniture untouched. A page whose prose sits at 11px is the defect this round
       exists to remove, and this is the only pass that sees every element of every page
       — composed or hand-authored — at its final size.
    2. **The ladder** (`typography.snap_voice`): the floored size lands on a step of the
       deck's own scale, so the ladder does not fill with one-off values.
    3. **The box the text needs**, measured at the width the type will actually be set
       at. `+0.5pt` of tolerance because the geometry is emitted at two decimals.

    **`y` is never touched.** An earlier version of this round tried to move pages (and
    then to compress their gaps) so an over-long page would fit. It was measured and
    rejected: moving type without moving the hairlines authored between it drew three
    1pt rules through the 32px numerals beside them (`rule-crosses-text` 7 → 14), and
    compressing the gaps of a hand-authored page pulled one block above another on p09
    (`text-collision`, with a `blk-rule` between them). Placement belongs to the layer
    that measured the content — `compose`'s strategies, which grow a band from the bands
    that have slack, trade width for height, and draw a figure in the room the page can
    spare. A page that still overflows is reported by `out-of-canvas`, and splitting it
    is an editorial decision.

    **The settled size is written back into `page.raw['layers']` (R21).** A `Page` holds
    its geometry twice — `page.elements` (what the audit measures) and
    `page.raw['layers']` (what the builder renders) — and R12 named the failure mode of
    updating one: "the rendered page and the measured page disagree by exactly the
    amount it fixed". This pass updated only the elements, and `fill.apply_to_page`
    rebuilds `page.elements` from `page.raw['layers']` on any page it moves, so every
    page the geometry pass touched got its *pre-floor* sizes back. Measured: `p17-cases`
    kept `num-55-unit` at 11px (8.25 delivered points) while the same layer on
    `p08-labour` — a page `fill` did not move — was correctly at 14px. The floor was
    applied and then thrown away by the next pass, one page at a time.
    """
    from .typography import measure_text, snap_voice
    from .voice import settle_raw

    layers = page.raw.get('layers')
    for element in page.elements:
        if element.kind not in ('text', 'number'):
            continue
        declared = element.raw.get('size')
        settled, _changes = settle_raw(element.raw, kind=element.kind)
        settled = snap_voice(settled, dna)
        # The net move, floor and ladder together: what the author wrote versus what this
        # page will actually ship. Recorded here rather than from `_changes` because the
        # ladder runs after the floor, and a two-step move reported as one would be a
        # different story than the one the reader sees.
        try:
            before = float(declared)
            after = float(settled.get('size') or before)
        except (TypeError, ValueError):
            before = after = None
        if before is not None and abs(after - before) > 0.01:
            page.size_floor_changes.append(
                {'element': element.name or '', 'from': round(before, 2),
                 'to': round(after, 2)})
        # Did the floor move this layer's size? If it did, the box it was measured in is
        # now too narrow for the lines the author broke, and the renderer will re-wrap
        # them — the collision lands on the layer below. Widen before the write-back so
        # the box, the audit and the builder all read the same rectangle.
        try:
            raised = float(settled.get('size') or 0.0) > float(element.raw.get('size') or 0.0) + 0.01
        except (TypeError, ValueError):
            raised = False
        if settled != element.raw:
            element.raw = settled
        if raised:
            _widen_for_authored_lines(page, element, dna)
            if isinstance(layers, list) and element.index < len(layers):
                target = layers[element.index]
                if isinstance(target, dict):
                    target['w'] = element.w
                    target['x'] = element.x
        # The write-back, by the layer's own identity rather than its position: the
        # name is what `_norm_element` read, and a name-less layer is matched on the
        # index it was built with.
        if isinstance(layers, list) and element.index < len(layers):
            target = layers[element.index]
            if isinstance(target, dict) and (
                    not element.name or str(target.get('name') or '') == element.name):
                if target is not element.raw:
                    merged = dict(target)
                    merged.update({key: value for key, value in element.raw.items()
                                   if key in ('size', 'voiceRegister', 'runs')
                                   or key.endswith('Size')})
                    layers[element.index] = merged
                    element.raw = merged
        # Re-measured on every load, not only when this pass changed something:
        # `element.h` comes from the *declared* geometry in the JSON, and a page composed
        # in an earlier build carries a box that no longer matches its own text.
        # Re-measuring unconditionally is what makes the pass idempotent — the same spec
        # produces the same boxes on every run, which is the property the whole
        # "measured, not declared" contract rests on.
        capped = dict(element.raw)
        capped['_settledWidth'] = True
        measured = measure_text(capped, dna, element.w, max(element.h, 8.0))
        needed = float(measured.get('height') or 0.0)
        if needed > element.h + 0.5:
            element.h = needed


def _recentre(page: Page) -> None:
    """Move a page's content back inside the frame after the floor grew it.

    Only text boxes are considered for the *measurement* of the overflow — a
    full-bleed image or a background panel is supposed to run past the edge — but
    every element on the page moves by the same delta, so the composition keeps its
    internal relations exactly. Furniture moves too: a footer that stayed put while
    the body above it moved down would be the one element the reader notices.

    **A page that grew at the top moves down; a page that grew at the bottom is
    compressed, not translated.** Those are different failures and only one of them
    has a translation for an answer:

    * ink starting above the safe area (`high < EDGE_CUT`) — the floor pushed the
      first line up because everything under it also moved down. Shifting the page
      down by the difference restores the margin and costs nothing: there was room
      below, since the page used to fit.
    * ink ending past the safe area (`low > limit`) — the page genuinely needs more
      height than the frame has. Translating would take the top off instead, which is
      trading one cut for another. So the air between the elements is closed, in
      order, until the ink fits: `gapBefore` shrinks per element, and when every gap
      is gone the page is reported by `out-of-canvas` rather than silently squashed.
    """
    from .common import CANVAS_H, CANVAS_W, EDGE_CUT

    movable = [element for element in page.elements if not element.raw.get('bleed')]
    texts = [element for element in movable if element.kind in ('text', 'number')]
    if not texts:
        return
    limit = CANVAS_H - EDGE_CUT
    high = min(element.y for element in texts)
    low = max(element.y + element.h for element in texts)

    # **Compression does both ends, so this pass only calls it.** An earlier version
    # shifted the page down to restore the top margin and *then* compressed, which
    # undid the shift: `p10` and `p11` were lifted to 20 and are still reporting tops
    # of −3.0 and −21.7. `_compress` now lifts the ink above the safe area as its
    # first step and closes the gaps for the rest, so there is exactly one place a
    # page's vertical geometry is settled and no ordering to get wrong.
    #
    # **A lift takes room from the bottom, so the two ends are settled in one call.**
    # `p10`/`p11` are hand-authored pages whose footer already sits on the safe line:
    # lifting their ink to 20 pushes the footer to 723, and there is no gap left to
    # close because the page used every point it had. That is the honest outcome —
    # the page needs 20 more points than it has — and it is reported as
    # `out-of-canvas` rather than absorbed by silently clipping the source line.
    #
    # **Compression is off, and that is the round's decision rather than an omission.**
    #
    # It was written, measured, and rejected. Closing the gaps between a page's boxes
    # moved the *text* while the hairlines authored between them stayed put, so three
    # 1pt rules ended up drawn through the 32px numerals beside them — `rule-crosses-text`
    # went 7 → 14 — and a figure's marks left their own scale (`figure-mark-offscale`, a
    # blocker). A pass that moves type without moving the geometry authored around it is
    # not a repair; it is a new defect with a plausible story.
    #
    # What replaces it is the composition layer's own budget, which moves content *and*
    # its geometry together: `_strategy_figures` grows a band from the bands that have
    # slack, `_strategy_field` trades width for height, a figure draws in the room the
    # page can spare, and `_stack` compresses gaps within one column where it can see
    # both ends. A page that overflows anyway is reported by `out-of-canvas` — a page
    # that needs splitting, which is an editorial decision and not one this pass can
    # make on the author's behalf.
    _ = (CANVAS_W, high, low)




def _compress(page: Page, texts: list, overflow: float) -> None:
    """Close the gaps between a page's text boxes until its ink fits.

    Gaps only. Shrinking a box would clip the type the floor just made readable, and
    moving one box without the others would break the relations the page was composed
    from. The gap above a box is the one thing whose size carries no meaning the
    reader can check — so it is the first thing to spend, and it is spent evenly
    across the page so no single spacing looks arbitrary.

    **Ink above the top margin is handled first and differently.** p11's eyebrow sits
    at y = −21.7 because the page's own stack moved everything below it downward when
    its prose grew; a gap cannot fix that, because there is no gap above the first
    element. So an element whose top is above the safe area is lifted *down* to it,
    and everything below it follows by the same amount — which is exactly the
    translation `_recentre` would apply, at page scale, and it is applied here so the
    compression below sees the corrected stack.
    """
    from .common import EDGE_CUT

    ordered = sorted(texts, key=lambda element: element.y)
    top = ordered[0].y if ordered else EDGE_CUT
    if top < EDGE_CUT - 0.5:
        lift = EDGE_CUT - top
        # Lift **every** movable element, not only the text: a `dialogue-scrim` or a
        # panel is the ground the type sits on, and moving the type off its ground is
        # a worse page than the one being repaired.
        for element in page.elements:
            if element.raw.get('bleed'):
                continue
            element.y = element.y + lift
            if element.raw.get('y') is not None:
                element.raw = dict(element.raw)
                element.raw['y'] = round(float(element.raw['y']) + lift, 2)
        ordered = sorted(texts, key=lambda element: element.y)

    gaps = []
    cursor = None
    for element in ordered:
        if cursor is not None:
            gap = element.y - cursor
            if gap > 1.0:
                gaps.append((element, gap))
        cursor = max(cursor or 0.0, element.y + element.h)
    if not gaps:
        return
    total = sum(gap for _, gap in gaps)
    take = min(overflow, total)
    if take <= 0:
        return
    consumed = 0.0
    for element, gap in gaps:
        share = take * gap / total
        consumed += share
        element.y = element.y - consumed
        if element.raw.get('y') is not None:
            element.raw = dict(element.raw)
            element.raw['y'] = round(float(element.raw['y']) - consumed, 2)


def _settle_overset(page: Page, dna) -> None:
    """Push apart two display numerals whose *ink* overlaps, keeping the reading.

    A pair of big numerals side by side is the oldest display move there is, and the
    author places them by eye: p14 sets `280 ×` at x=64 w=480 and `415 TWh` at x=470
    w=320, a 10px overlap of the declared boxes that reads as deliberate. It is not
    deliberate any more once the widths are measured: `280` inks 388px of its 480px
    box and `415 TWh` starts at 470, so PowerPoint overlaps 7.7px of actual glyph —
    the `0` of 280 and the `4` of 415 share a vertical band 123px tall. On the page
    that is two numbers printed into each other.

    The reason this belongs here rather than in the page is the same reason the
    furniture pass does: the author cannot be asked to re-place a box every time the
    width model improves, and the boxes were correct under the old one. What is
    stable is the *relation* — 415 must sit to the right of 280 and below its top —
    so the pass preserves order and only increases the gap.

    **Nudge, never reflow.** The moved element keeps its size, colour and baseline
    band; it moves right by the overlap plus a two-pixel hairline. Only display-sized
    numerals are candidates (>= 54), only when both are visible ink, and never when
    either declares `allowOverlap` or `bleed`: a numeral deliberately printed over a
    photograph or another letterform is a technique, and the audit has a flag for it.
    """
    from .measure import text_width
    from .typography import measure_text as _measure

    limit = CANVAS_W - EDGE_CUT

    def _display_size(element: 'Element') -> float:
        sizes = [float(element.raw.get('size') or 0.0)]
        for group in (element.raw.get('runs') or []):
            for run in (group if isinstance(group, list) else [group]):
                if isinstance(run, dict):
                    sizes.append(float(run.get('size') or 0.0))
        return max(sizes)

    candidates = [element for element in page.elements
                  if element.kind in ('text', 'number')
                  and not element.decorative
                  and not element.raw.get('allowOverlap')
                  and not element.raw.get('bleed')
                  # **A unit is not a second numeral.** `numeral_element` emits a value
                  # and its unit as two layers, deliberately overlapping in x: the `%`
                  # hangs off the digits' advance, and its box starts inside the value's
                  # box by design. Reading that as two display numerals fighting for the
                  # same line moved p09's `88` 57.9 points right — into the prose column
                  # beside it — while the unit stayed put, so the pair printed as `8 8`
                  # and `%` in the wrong places. A layer whose name says `-unit` is part
                  # of the numeral, and this pass has nothing to say about it.
                  and not str(element.name or '').lower().endswith('-unit')
                  and _display_size(element) >= 54.0]
    if len(candidates) < 2:
        return

    def ink(span: 'Element') -> tuple[float, float, float, float] | None:
        text = str(span.raw.get('text') or '').strip()
        width = 0.0
        height = 0.0
        if text:
            family = str(span.raw.get('font') or 'display')
            family = dna.font(family) if family in dna.fonts else family
            size = float(span.raw.get('size') or 12)
            tracking = float(span.raw.get('tracking') or 0)
            # **Ink is the widest *line*, not the widest concatenation.**
            #
            # A display headline is authored with explicit breaks — p09's is
            # `普及很快，\n见效很慢。` — and `text_width` on the whole string measures both
            # lines as one, including the break: 635.5 for a headline whose widest line
            # is 270. That made this pass believe the headline reached 699.5 when it
            # reaches 334, so it slid p09's `88` 57.9 points right to clear a collision
            # that did not exist — and put the numeral, its `%` and the pair's box into
            # the next column's label.
            #
            # A numeral is one line by construction, so this changes nothing for the
            # marks the pass was written for; it changes everything for a headline that
            # happens to be display-sized on the same page.
            lines = [line for line in text.split('\n')] or [text]
            width = max(text_width(line, family, size, True, tracking)
                        for line in lines)
            height = _measure(span.raw, dna, span.w, max(span.h, 8.0)).get('height') or 0.0
        else:
            for group in (span.raw.get('runs') or []):
                for run in (group if isinstance(group, list) else [group]):
                    if not isinstance(run, dict):
                        continue
                    family = str(run.get('font') or span.raw.get('font') or 'display')
                    family = dna.font(family) if family in dna.fonts else family
                    size = float(run.get('size') or 12)
                    width += text_width(str(run.get('text') or ''), family, size, True,
                                        float(run.get('tracking') or 0))
                    height = max(height, _measure({'runs': [[run]], 'font': family,
                                                   'size': size},
                                                  dna, span.w, max(span.h, 8.0)
                                                  ).get('height') or 0.0)
        if width <= 0 or height <= 0:
            return None
        return (span.x, span.y, span.x + width, span.y + height)

    ordered = sorted(candidates, key=lambda element: element.x)
    for index, first in enumerate(ordered[:-1]):
        for second in ordered[index + 1:]:
            a = ink(first)
            b = ink(second)
            if not a or not b:
                continue
            dx = min(a[2], b[2]) - max(a[0], b[0])
            dy = min(a[3], b[3]) - max(a[1], b[1])
            if dx <= 0 or dy <= 0:
                continue
            # Shift only the later-reading numeral, and only to the right: reversing
            # the order would change what the line says.
            shift = round(dx + 2.0, 2)
            if second.x + shift + (b[2] - b[0]) > limit:
                continue
            # **A numeral may not be pushed out of its own column.** The canvas edge was
            # the only bound this pass knew, so on `p09` it slid `88` 57.9pt right — out
            # of a 270pt column that ends at 900 — to clear a neighbour it had mis-read,
            # and `column-overflow` reported it as a blocker the moment the column was
            # stamped. Two numerals overlapping is a design question (a page may print
            # them into each other on purpose, and `allowOverlap` says so); a numeral
            # printed over the next column's prose is not.
            frame = second.raw.get('columnFrame')
            if frame:
                frame_limit = float(frame[0]) + float(frame[1])
                if second.x + shift + (b[2] - b[0]) > frame_limit + 0.5:
                    continue
            second.x = round(second.x + shift, 2)
            second.raw['x'] = second.x
            # **A numeral travels with its unit.** `numeral_element` emits `88` and `%`
            # as two layers, and the `%` is positioned from the value's *ink* advance.
            # Moving the value alone therefore leaves its unit behind: p09's `88` was
            # separated 57.9 points and the `%` stayed put, so the pair printed as two
            # overlapping texts — `text-collision` at 120% of the unit's em, reported
            # against the numeral it belongs to. One object, one movement.
            suffix = '-unit'
            base = str(second.name or '')
            if base.endswith('-value'):
                partner = base[:-len('-value')] + suffix
                for other in page.elements:
                    if str(other.name or '') != partner:
                        continue
                    other.x = round(other.x + shift, 2)
                    other.raw['x'] = other.x
                    break


def _rect_behind(page: Page, element) -> str | None:
    """The fill of the **tightest** solid rect that contains this text element, if any.

    **A hand-written card is a surface, and it does not declare itself.** A composer builds
    its labels with `onFill` because it measured the fill it drew. A page's author places
    a rect and then a text box on top of it, and nothing in the spec says the two are a
    pair — but geometrically they are, and the audit measures the pixels, where the pair is
    plain: `technical-mechanism p01-cover` sets `#939BA0` on a `#DCE2E7` card and reads
    **2.16:1**, while the same colour on the page's own `#08141C` room would read 6.6:1.

    So the surface pass asks geometry, not metadata: a solid-filled rect that covers the
    text's box and is not itself text is the thing the text sits on.

    **The innermost rect wins, not the outermost.** This used to take the largest area,
    reasoning that "cards nest and the outermost one is the background of the card". That
    is backwards: the text sits on the innermost card, so the innermost fill is its
    surface. Measured on `community c09` — a `#F2F0EA` label inside a `#2F5F68` band
    inside a `#EFEDE6` ground:

        core     (280, 296)-(760, 352)   #2F5F68   contains the label
        ground   (0, 0)-(1280, 720)      #EFEDE6   also contains it, 34x the area

    The largest-area rule picked the ground, so the pass measured the light label against
    the light page (1.03:1), decided it was invisible, and "repaired" it to `#171A1B` —
    which then sat on the band at **2.46:1**, genuinely unreadable. The engine destroyed a
    perfectly legible label and the audit reported the damage as the author's fault.

    Returns ``None`` when the page has no such rect, which is every ordinary paragraph.
    """
    best = None
    for candidate in getattr(page, 'elements', []) or []:
        if candidate is element or candidate.kind not in ('rect', 'group'):
            continue
        fill = candidate.raw.get('fill') or {}
        colour = fill.get('color') if isinstance(fill, dict) else None
        if not (isinstance(colour, str) and colour.startswith('#')):
            continue
        if float(fill.get('opacity', candidate.raw.get('opacity') or 100) or 0) < 60:
            continue
        cx0, cy0, cx1, cy1 = candidate.bounds()
        ex0, ey0, ex1, ey1 = element.bounds()
        # Containment with a small tolerance: a label is *inside* its card, not equal to it.
        #
        # **The bottom edge said `- 1`, and that one sign hid every card.** The tolerance
        # has to be symmetric: `ex1 > cx1 + 1` allows the label to reach 1px past the right
        # edge, so the bottom must allow 1px past too. It read `ey1 > cy1 - 1`, which asks
        # the label to finish at least 1px *above* the card's bottom — and a label set to
        # fill its chip finishes a hair below it (`note-01-index` ends at 496.13 against a
        # chip ending at 496.0). Every such label was judged "not contained", so the pass
        # fell through to the page ground and measured it against the wrong colour:
        # `#1A0A08` on the cream chip is fine, but it was scored against the red ground at
        # 2.95:1 and reported as the author's mistake.
        if ex0 < cx0 - 1 or ey0 < cy0 - 1 or ex1 > cx1 + 1 or ey1 > cy1 + 1:
            continue
        area = (cx1 - cx0) * (cy1 - cy0)
        if best is None or area < best[0]:
            best = (area, colour)
    return best[1] if best else None


def _adapt_to(colour: str, surface: str, floor: float, dna=None) -> str:
    """Buy enough luminance for `colour` to clear `floor` against `surface`.

    The one place the mixing loop lives, so the "make it visible" pass and the
    "make it readable" pass cannot disagree about how a colour is moved. Order:

    1. already at or above the floor — unchanged;
    2. the palette's opposite pole, when the colour *is* the surface (see
       `_adapt_for_surface` for why a mix cannot fix that case);
    3. a mix toward the surface's opposite, in 6% steps.
    """
    from .common import contrast_ratio, mix, relative_luminance

    if not isinstance(colour, str) or not colour.startswith('#'):
        return colour
    if contrast_ratio(colour, surface) >= floor:
        return colour
    if dna is not None and contrast_ratio(colour, surface) < 1.6:
        for name in ('paper', 'ink', 'foreground'):
            candidate = dna.color(name)
            if isinstance(candidate, str) and candidate.startswith('#') \
                    and contrast_ratio(candidate, surface) >= floor:
                return candidate
    target = '#FFFFFF' if relative_luminance(surface) < 0.35 else '#000000'
    best = colour
    for step in range(1, 17):
        candidate = mix(colour, target, step * 0.06)
        best = candidate
        if contrast_ratio(candidate, surface) >= floor:
            break
    return best


def _page_surface(page: Page, dna) -> str:
    """The colour a page is actually painted on — the basis for legibility.

    **A scrim is a surface too, and R21 paid for this already.** `dialogue` and
    `monument` pages paint a full-canvas veil over the page — `dialogue-scrim` is a
    gradient of the deck's `ink` from 96% opacity to 0 — and every text layer on that
    page then sits on the *dark* end of it. Reading the page's `background` (which is
    empty, because the veil is a layer and not a background) said "cream", so this
    function returned the room colour and every contrast decision was made against a
    surface nobody looks at. Measured on `data-report p07-cost`: `p07-body` at 16px came
    out **1.2:1** on the veil, and four tick labels came out between 1.1:1 and 1.7:1.

    So the reading order is:

    1. an explicitly declared page `background` (the author's strongest statement);
    2. a full-canvas veil layer — its *darkest* opaque stop, which is the part of the
       page the type is placed on;
    3. the role's inherited surface, then the room.

    A veil is recognised by what it is, not by its name: a decorative rect covering
    ≥90% of the canvas whose fill is a gradient (or a solid) reaching at least 60%
    opacity. Naming `dialogue-scrim` would tie this to one strategy; the shape is the
    evidence.
    """
    bg = page.background or {}
    colour = bg.get('color') or bg.get('fill')
    if isinstance(colour, dict):
        stops = colour.get('gradient') or []
        colour = stops[0].get('color') if stops and isinstance(stops[0], dict) else None
    if colour is None:
        colour = _veil_surface(page)
    if colour is None:
        inherited = _surface_for(page.raw, page.role, dna)
        if inherited:
            return inherited
        colour = dna.background
    return dna.color(str(colour))


def _veil_surface(page: Page) -> str | None:
    """The colour of a full-canvas veil, if the page carries one. See `_page_surface`."""
    from .common import CANVAS_H, CANVAS_W

    best = None
    for element in getattr(page, 'elements', []) or []:
        if element.kind not in ('rect', 'image', 'group'):
            continue
        if element.area < CANVAS_W * CANVAS_H * 0.90:
            continue
        fill = element.raw.get('fill') or {}
        stops = fill.get('gradient') if isinstance(fill, dict) else None
        candidates = []
        if isinstance(stops, list) and stops:
            for stop in stops:
                if not isinstance(stop, dict):
                    continue
                if float(stop.get('opacity', 100) or 0) < 60:
                    continue
                value = stop.get('color')
                if isinstance(value, str) and value.startswith('#'):
                    candidates.append(value)
        elif isinstance(fill, dict):
            value = fill.get('color')
            if isinstance(value, str) and value.startswith('#'):
                candidates.append(value)
        if not candidates:
            continue
        # The type sits on the *most opaque* stop, not on the average of the gradient.
        darkest = candidates[0]
        best = darkest if best is None else best
        if best is not None:
            return best
    return best


_BLOCK_KINDS = {
    'eyebrow', 'kicker', 'headline', 'display', 'lede', 'body', 'fact', 'metric',
    'stat', 'quote', 'source', 'note', 'index', 'caption', 'pill', 'list', 'facts',
    'rule', 'chart', 'figure', 'image', 'label',
    'stack', 'columns', 'column', 'row', 'grid',
    # V3 vocabulary
    'numeral', 'oversize', 'vertical', 'ring', 'arc', 'scrim', 'typeplate',
    'ticks', 'bars', 'metaphor',
}

# The five fields a figure proposal must declare. Anything less and the mark's
# meaning is unwritten, which is how a hand-typed number gets to look like a fact.


def _check_blocks(node, dna, problems: list[str], path: str, depth: int = 0) -> None:
    """Validate block kinds wherever blocks hide inside a strategy declaration."""
    if depth > 6:
        return
    if isinstance(node, dict):
        kind = node.get('kind')
        if isinstance(kind, str) and kind.strip().lower() in _BLOCK_KINDS:
            lowered = kind.strip().lower()
            if lowered in ('stack', 'columns', 'column', 'row'):
                if not isinstance(node.get('blocks'), list) or not node.get('blocks'):
                    problems.append(f'{path}: a {lowered} block needs a "blocks" list')
            elif lowered == 'grid':
                if not isinstance(node.get('cells'), list) or not node.get('cells'):
                    problems.append(f'{path}: a grid block needs a "cells" list')
            elif lowered in ('chart', 'figure', 'image'):
                if lowered == 'figure':
                    # A figure is not declared by data or a source path: it is
                    # declared by a proposal, and every part of the proposal has to
                    # be present before the build can compute anything.
                    if not isinstance(node.get('proposal'), dict):
                        problems.append(f'{path}: a figure block needs a "proposal"')
                elif not (node.get('data') or node.get('src') or node.get('path')):
                    problems.append(f'{path}: a {lowered} block needs "data" or "src"')
            elif lowered in ('list', 'facts', 'index'):
                if not isinstance(node.get('items'), list) or not node.get('items'):
                    problems.append(f'{path}: a {lowered} block needs a non-empty "items" list')
            elif lowered == 'metric':
                if node.get('value') is None and node.get('text') is None:
                    problems.append(f'{path}: a metric block needs "value"')
            elif lowered in ('numeral', 'oversize'):
                if node.get('value') is None and node.get('text') is None:
                    problems.append(f'{path}: a {lowered} block needs "value"')
            elif lowered == 'scrim' or lowered in ('ticks', 'bars', 'metaphor', 'ring', 'arc'):
                pass  # drawn from parameters, no text of their own
            elif lowered == 'typeplate':
                if not (node.get('src') or node.get('path')):
                    problems.append(f'{path}: a typeplate block needs "src"')
                if node.get('text') is None:
                    problems.append(f'{path}: a typeplate block needs "text"')
            elif lowered == 'rule':
                pass  # a rule is drawn from colour and thickness, no text
            elif node.get('text') is None:
                problems.append(f'{path}: a {lowered} block needs "text"')
        for key, value in node.items():
            if key in ('data', 'series'):
                continue
            _check_blocks(value, dna, problems, f'{path}.{key}', depth + 1)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            _check_blocks(item, dna, problems, f'{path}[{index}]', depth + 1)


_COLOR_KEYS = ('color', 'trackColor', 'lineColor', 'labelColor', 'valueColor',
               'noteColor', 'centerColor', 'captionColor', 'rootColor', 'stageColor')


def resolve_palette(node, dna):
    """Turn palette *names* ('accent', 'ash') into hex everywhere in a spec node.

    Palette names are the whole point of a Visual DNA: a page says
    ``"color": "accent"`` and the deck-wide palette decides what that means.
    Without this pass the name reaches DrawingML as an invalid hex literal and
    PowerPoint silently substitutes a theme colour — usually a blue that appears
    nowhere in the design.
    """
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            if key in _COLOR_KEYS and isinstance(value, str):
                out[key] = dna.color(value, value)
            elif key == 'colors' and isinstance(value, list):
                out[key] = [dna.color(v, v) if isinstance(v, str) else v for v in value]
            elif key == 'fill':
                out[key] = _resolve_fill(value, dna)
            elif key == 'background' and isinstance(value, dict):
                out[key] = _resolve_fill(value, dna)
            else:
                out[key] = resolve_palette(value, dna)
        return out
    if isinstance(node, list):
        return [resolve_palette(item, dna) for item in node]
    return node


def _resolve_fill(fill, dna):
    if isinstance(fill, str):
        return dna.color(fill, fill)
    if not isinstance(fill, dict):
        return fill
    out = dict(fill)
    if isinstance(out.get('color'), str):
        out['color'] = dna.color(out['color'], out['color'])
    if isinstance(out.get('gradient'), list):
        stops = []
        for stop in out['gradient']:
            if isinstance(stop, dict):
                stop = dict(stop)
                if isinstance(stop.get('color'), str):
                    stop['color'] = dna.color(stop['color'], stop['color'])
            stops.append(stop)
        out['gradient'] = stops
    return out


def _fan_out_elements(elements):
    for element in elements:
        yield element
        for child in _fan_out_elements(element.children):
            yield child


# The contrast below which a word is not quiet, it is absent. See `resolve_spec_palette`:
# 3.0 is the large-text floor in WCAG, the point at which "low contrast" stops being a
# stylistic choice and becomes a missing word. A colour under it was not measured by its
# author against the surface it landed on, so the pass re-tints it whether the author wrote
# a palette name or a hex.
INVISIBLE_CONTRAST = 3.0


def _adapt_for_surface(colour: str, surface: str, size: float, dna=None) -> str:
    """Buy luminance for a palette colour that would fail on this page's surface.

    A palette slot is *semantic*: "muted" means "secondary text", not "#8B857C". On a
    coal page secondary text can be warm grey; on a paper page the same hex is 3.1:1
    and unreadable. Resolving the name once for the whole deck is therefore wrong for
    any deck that lives on more than one surface — which is every deck with a paper
    section. So the hex is adapted per page, keeping the hue and mixing toward the
    surface's opposite only as far as the threshold requires.

    **A colour equal to its own surface is not adapted, it is replaced.** `identity`'s
    night rooms invert the palette: on a dark room the slot named `ink` holds the *dark*
    value and `paper` holds the light one, because on a dark room the primary ink is the
    light one. A hand-written page that asks for `ink` therefore asks for the cave wall it
    is standing on. Measured on `seasonal-basin p01-cover`: `blk-lede` at 20px resolved to
    `#1B2226` on a `#15171A` surface — **1.11:1** — and the mix loop returned its best
    attempt, which for a near-black on near-black is still near-black. Two covers were
    unreadable for that reason.

    So when the colour is indistinguishable from its surface (< 1.6:1), mixing is the
    wrong instrument: the palette's opposite pole is used (`paper`/`ink`, whichever is not
    the surface). A hue shift is honest here — the author asked for "the ink", and on this
    room the ink is the light one.
    """
    from .common import contrast_ratio, mix, relative_luminance

    if not isinstance(colour, str) or not colour.startswith('#'):
        return colour
    threshold = 3.0 if size >= 28 else 4.5
    if contrast_ratio(colour, surface) >= threshold:
        return colour
    if dna is not None and contrast_ratio(colour, surface) < 1.6:
        for name in ('paper', 'ink', 'foreground'):
            candidate = dna.color(name)
            if isinstance(candidate, str) and candidate.startswith('#') \
                    and contrast_ratio(candidate, surface) >= threshold:
                return candidate
    target = '#FFFFFF' if relative_luminance(surface) < 0.35 else '#000000'
    best = colour
    for step in range(1, 14):
        candidate = mix(colour, target, step * 0.06)
        best = candidate
        if contrast_ratio(candidate, surface) >= threshold:
            break
    return best


def resolve_spec_palette(spec: 'Spec') -> None:
    """Resolve palette *names* to hex, per page, against that page's own surface.

    Two passes are needed and the order matters: names resolve to the palette's
    nominal hex first (so composition and layout see concrete colours), then text
    colours are adapted to the surface they will actually sit on.
    """
    for page in spec.pages:
        surface = _page_surface(page, spec.dna)
        for element in _fan_out_elements(page.elements):
            # Remember which colours were palette *names*: an explicit hex is a value
            # the author measured and must survive untouched. Only a name is a request
            # for "the secondary colour", and a request may be satisfied any way that
            # keeps the type legible.
            named = isinstance(element.raw.get('color'), str) \
                and not str(element.raw['color']).startswith('#')
            element.raw = resolve_palette(element.raw, spec.dna)
            # **A measurement made against a fill outranks "the author typed a hex".**
            #
            # `named` below is the normal gate: a colour the author wrote as a hex is a
            # value they measured and this pass leaves it alone. But a colour computed by
            # `figrender._contrast_text` is *also* a hex, and it is a measurement this pass
            # must hold to its own floor — which is why the `onFill` branch sits above the
            # `named` gate rather than after it. The first version put it below, so it never
            # ran on the very layers it was written for: `scale-bar-lb-01` arrived as the
            # deck's paper at 4.32:1 and was accepted, because a hex that is not a palette
            # name is a hex nobody re-checks.
            fill = element.raw.get('onFill')
            if fill is not None and element.kind in ('text', 'number'):
                from .common import contrast_ratio, mix
                from .audit import MIN_CONTRAST_BODY, MIN_CONTRAST_LARGE
                size = float(element.raw.get('size') or 24)
                floor = MIN_CONTRAST_LARGE if size >= 28 else MIN_CONTRAST_BODY
                colour = element.raw.get('color')
                if isinstance(colour, str) and colour.startswith('#') \
                        and contrast_ratio(colour, fill) < floor:
                    best, best_ratio = colour, contrast_ratio(colour, fill)
                    for target in ('#FFFFFF', '#000000'):
                        for step in range(1, 12):
                            candidate = mix(colour, target, step * 0.1)
                            ratio = contrast_ratio(candidate, fill)
                            if ratio > best_ratio:
                                best, best_ratio = candidate, ratio
                            if ratio >= floor:
                                break
                        if best_ratio >= floor:
                            break
                    element.raw = dict(element.raw)
                    element.raw['color'] = best
                continue
            if element.kind not in ('text', 'number'):
                continue
            size = float(element.raw.get('size') or 24)
            colour = element.raw.get('color')
            # **"The author typed a hex" protects a measurement, not an invisible word.**
            #
            # The gate below is right about its own case: a hex the author measured against
            # this page must not be tinted by a later pass. But a colour that is *the same
            # colour as the paper it sits on* was not measured — measured against what? The
            # report says 1.11:1, which is below the point at which a reader sees text at
            # all, and `seasonal-basin`'s two cover sentences arrived that way from a
            # hand-written `ink` on a night room where `identity` had inverted the palette.
            #
            # So this one reading runs whether or not the colour came from a name, and only
            # for the case it is about: type that cannot be seen. Every other explicit hex
            # keeps the old behaviour exactly.
            #
            # **The threshold is "a reader cannot find this word", not "below the house
            # floor".** Two ranges were tried and both were wrong in different directions:
            #
            #   1.6:1  let `blk-eyebrow` through at 1.95:1 — a 14px dark-teal eyebrow on a
            #          night cover that a reader genuinely cannot see.
            #   4.5:1  charged 49 majors on `data-report` in one build, because it also
            #          re-tinted the *decorative-by-declaration* labels that the audit
            #          exempts and the muted captions that sit between 3:1 and 4.5:1 on
            #          purpose.
            #
            # The line this pass is about is visibility, and 3.0:1 is the industry's own
            # large-text floor — the point below which WCAG stops calling something text.
            # Below it a word is not quiet, it is absent, and no author measured it that
            # way. At or above it the colour is the author's, and the audit prints the rest.
            if isinstance(colour, str) and colour.startswith('#'):
                from .common import contrast_ratio
                # **A hand-written card is a surface too.** See `_rect_behind`: the
                # composer's labels declare `onFill`; a page's author does not, so the
                # pair is found by geometry. This is the only reading in the deck that can
                # see `technical-mechanism p01-cover`'s `#939BA0` on a `#DCE2E7` card at
                # 2.16:1 — its own room is `#08141C`, against which the same grey reads
                # 6.6:1, so every page-level reading calls that label legible.
                surface_here = _rect_behind(page, element) or surface
                if contrast_ratio(colour, surface_here) < INVISIBLE_CONTRAST:
                    from .audit import MIN_CONTRAST_BODY, MIN_CONTRAST_LARGE
                    # **A word that was invisible is brought all the way to readable, not
                    # just to visible.** The first version handed `_adapt_for_surface` the
                    # size and let it stop at the large-text floor, so `#939BA0` on a
                    # `#DCE2E7` card came out `#7B7F82` at **3.09:1** — over the line this
                    # branch was written for and still under the 4.5:1 the report holds a
                    # 14px label to, so the same finding came back one build later. A repair
                    # aims at the floor the audit uses, or it merely moves the number.
                    floor = MIN_CONTRAST_LARGE if float(size) >= 28 else MIN_CONTRAST_BODY
                    adapted = _adapt_to(colour, surface_here, floor, spec.dna)
                    if adapted != colour:
                        _note_repair(spec, page, element, 'color', colour, adapted,
                                     surface_here, contrast_ratio(colour, surface_here),
                                     floor, 'under the visibility floor (below '
                                     f'{INVISIBLE_CONTRAST:g}:1) on the surface it sits on')
                        element.raw = dict(element.raw)
                        element.raw['color'] = adapted
                        colour = adapted
            if not named:
                continue
            if isinstance(colour, str) and colour.startswith('#'):
                # **The same surface the visibility pass used.** This branch re-adapted
                # against `surface` (the page) after the branch above had already repaired
                # the colour against `_rect_behind` (the card), so the 4.66:1 it computed
                # was handed back to the page reading — which saw a mid-grey on a cream
                # room and "improved" it to `#7B7F82`, **3.09:1**. Measured twice, decided
                # by the second. One surface per element, read once.
                adapted = _adapt_for_surface(colour, _rect_behind(page, element) or surface,
                                             size, spec.dna)
                if adapted != colour:
                    from .common import contrast_ratio as _ratio
                    from .audit import MIN_CONTRAST_BODY as _body
                    here = _rect_behind(page, element) or surface
                    _note_repair(spec, page, element, 'color', colour, adapted, here,
                                 _ratio(colour, here), _body,
                                 'a palette name adapted to the surface it sits on')
                    element.raw = dict(element.raw)
                    element.raw['color'] = adapted
            for paragraph in element.raw.get('runs') or []:
                runs = paragraph if isinstance(paragraph, list) else [paragraph]
                for run in runs:
                    if not isinstance(run, dict):
                        continue
                    run_colour = run.get('color')
                    if not (isinstance(run_colour, str) and run_colour.startswith('#')):
                        continue
                    if run.get('colorExplicit'):
                        continue
                    run_size = float(run.get('size') or size)
                    run_here = _rect_behind(page, element) or surface
                    run_adapted = _adapt_for_surface(run_colour, run_here, run_size, spec.dna)
                    if run_adapted != run_colour:
                        from .common import contrast_ratio as _ratio
                        from .audit import MIN_CONTRAST_BODY as _body
                        _note_repair(spec, page, element, 'runs.color', run_colour,
                                     run_adapted, run_here, _ratio(run_colour, run_here),
                                     _body, 'a run inside a multi-style paragraph')
                    run['color'] = run_adapted
        page.background = resolve_palette(page.background or {}, spec.dna)


def _note_repair(spec: 'Spec', page: 'Page', element: 'Element', field_name: str,
                 before: str, after: str, surface: str, ratio: float, floor: float,
                 why: str) -> None:
    """Record one colour the legibility pass replaced, so the audit can report it.

    Kept separate from the three call sites because they all mean the same thing to a
    reader — *the engine changed your colour, here is which, to what, and against what
    surface* — and because a single shape means `_check_colour_repaired` needs one parser
    rather than three.
    """
    try:
        ratio = float(ratio)
    except (TypeError, ValueError):
        ratio = 0.0
    spec.colour_repaired.append({
        'page': page.label(),
        'element': element.raw.get('name') or f'#{element.index}',
        'field': field_name,
        'from': str(before),
        'to': str(after),
        'surface': str(surface),
        'ratio': round(ratio, 2),
        'floor': round(float(floor), 2),
        'why': why,
    })


def _resolve_voice(raw: dict, deck: dict, problems: list[str],
                   base_dir: str | None = None) -> dict | None:
    """Derive this deck's voice from its own words, at load time.

    **Why this lives in `load_spec` and not in a script.** A palette patched into a
    `deck.json` is a fixture, and a fixture is overwritten by the next build — R21 wrote
    eight identities by hand and R22 found three of them missing. Resolving the voice from
    the deck's title (and, when it declares one, its content graph) means the identity is a
    *function of the material*, so a rebuild reproduces it instead of erasing it.

    The three rules, in order:

    1. `deck.dna.voice` — the author named one. It wins, and must exist.
    2. `deck.dna.voiceLocked is False` or `deck.dna.palette` present with an explicit
       `voiceAuto: False` — the deck keeps its hand-written palette. The audit fixture and
       any deck asserting fixed colours use this.
    3. otherwise — derive from the deck's own title/subtitle, or from its content graph
       when `deck.content` points at one.

    Returns `{'dna', 'art', 'identity'}` or `None` when the deck keeps what it declared.
    """
    from . import identity

    dna_declared = deck.get('dna') if isinstance(deck.get('dna'), dict) else {}
    named = str(dna_declared.get('voice') or '').strip()
    if not named:
        # **`deck.identity.voice` is the same statement, one key over.**
        #
        # `identity.apply` and `dna_of` both write the voice into `deck.identity`, and a
        # `deck.json` produced by them carries it there rather than under `dna.voice`. The
        # first version of this resolver read only `dna.voice`, so every deck that had an
        # identity was still re-derived from its title on load — the sixth subject came
        # back as `dye-earth` (a pink room) instead of its own `grid-cyan`, and collided
        # with the eighth subject, which legitimately owns that voice. Reading both keys
        # means a deck that has chosen a voice is never re-guessed.
        named = str((deck.get('identity') or {}).get('voice') or '').strip()
    if dna_declared.get('voiceAuto') is False:
        return None
    # **Declaring a palette *is* the statement.**
    #
    # The old rule was: the voice wins unless the author writes `voiceAuto: false`. That made
    # "I chose these colours" insufficient — a palette written in full was replaced by a
    # voice derived from the title, and the only trace was a `dna-overridden` info nobody
    # reads. Measured on the specs in this repo: six declared a palette and never wrote the
    # key, so six decks rendered in colours their author had not asked for. One of them is a
    # fixture literally named `voice-True.json` that never says `true`.
    #
    # So the order is now the one a reader expects:
    #
    #   wrote a palette or fonts, said nothing -> what was written is kept
    #   wrote one of them, `voiceAuto: true`  -> the engine takes over, because it was asked to
    #   wrote neither                        -> the engine picks one from the title
    #
    # **Fonts count as a statement too, not just the palette.** The first version of this
    # rule protected only `palette`, which left the reverse asymmetry in place: an author who
    # declared a typeface had it replaced by the voice's stack, silently. That matters more
    # since `font-os-default` started asking authors to choose a family — a choice that does
    # not survive the loader is not a choice.
    #
    # A deck that already carries `identity.voice` (written by `identity.apply`) has named a
    # voice on purpose, so `named` short-circuits this and the recorded voice is re-applied.
    if (not named
            and dna_declared.get('voiceAuto') is not True
            and (dna_declared.get('palette') or dna_declared.get('fonts'))):
        return None
    if named:
        if named not in identity.VOICES:
            problems.append(f'deck.dna.voice: "{named}" is not one of the twelve voices '
                            f'({", ".join(identity.VOICE_NAMES[:4])}, …)')
            return None
    else:
        words = ' '.join([str(deck.get('title') or ''), str(deck.get('subtitle') or '')])
        content = deck.get('content')
        if content:
            candidate = str(content)
            if not os.path.isabs(candidate):
                candidate = os.path.normpath(os.path.join(base_dir or os.getcwd(),
                                                          candidate))
            if os.path.exists(candidate):
                try:
                    with open(candidate, encoding='utf-8') as handle:
                        graph = json.load(handle)
                    words += ' ' + ' '.join(str(node.get('text') or '')
                                            for node in (graph.get('nodes') or []))
                except Exception:                    # noqa: BLE001
                    pass
        derived = identity.derive(words, seed=str(deck.get('title') or ''))
        named = derived['voice']
    base = dict(dna_declared)
    return {'dna': identity.dna_of(named, base=base),
            'art': identity.art_of(named),
            'identity': {'voice': named,
                         'label': identity.VOICES[named]['label'],
                         'room': identity.VOICES[named]['room'],
                         'accent': identity.VOICES[named]['accent'],
                         'derivedFrom': 'engine/pptc/scene.py — resolved at load time '
                                        'from the deck\'s own words (R22 T5)'}}


def load_spec(source: dict | str, base_dir: str | None = None) -> Spec:
    """Validate a spec object or JSON file and return the model."""
    if isinstance(source, str):
        if os.path.exists(source):
            with open(source, 'r', encoding='utf-8') as handle:
                raw = json.load(handle)
            base_dir = base_dir or os.path.dirname(os.path.abspath(source))
        else:
            raw = json.loads(source)
    else:
        raw = source
    base_dir = base_dir or os.getcwd()
    problems: list[str] = []
    if not isinstance(raw, dict):
        raise SpecError(['top level: the spec must be a JSON object'])

    deck = raw.get('deck') or {}
    if not isinstance(deck, dict):
        problems.append('deck: must be an object')
        deck = {}
    # **A deck's identity is derived here, not pasted into the file.**
    #
    # R21's `scripts/_r21_identity.py --apply` wrote `deck.dna` / `deck.art` /
    # `deck.identity` into the eight `deck.json` files once, by hand. That is a *fixture
    # edit*, and it survives exactly until the next `build.py` run — which is why, when
    # R22 started, three of the eight decks had no identity block at all and two of them
    # (data-report, narrative-essay) were still drawing hand-written R20 palettes whose
    # accents `#B8451F` and `#8C3A1E` are not in the twelve-pigment table. V5 read the
    # three hand-written rooms as ΔE 3.53 apart and correctly called them one voice.
    #
    # So the voice is resolved at load time from the deck's own words, which is the only
    # version of it that survives a rebuild. `deck.dna.voice` names it when the author
    # wants a specific one; `deck.dna.voiceAuto: False` keeps a hand-written palette.
    declared_snapshot = (dict(deck.get('dna')) if isinstance(deck.get('dna'), dict) else {})
    voice = _resolve_voice(raw, deck, problems, base_dir)
    dna_overridden: dict[str, Any] = {}
    font_substituted: dict[str, Any] = {}
    if voice:
        deck = dict(deck)
        deck['dna'] = voice['dna']
        deck['art'] = voice['art']
        deck['identity'] = voice['identity']
        # The engine's own font substitutions travel with the dna so the audit can name
        # them; `identity._usable_fonts` writes `fontSubstituted` and it is not a spec key.
        font_substituted = dict(deck['dna'].get('fontSubstituted') or {})
        deck['dna'].pop('fontSubstituted', None)
        # **Record what the voice took away, before the declared block is discarded.**
        # Only keys the author actually wrote and the voice actually changed: an absent key
        # is not an override, it is a gap the voice is supposed to fill.
        for key in ('palette', 'fonts', 'background', 'foreground', 'grain', 'radius'):
            if key in declared_snapshot and declared_snapshot.get(key) != deck['dna'].get(key):
                dna_overridden[key] = declared_snapshot.get(key)
        raw = dict(raw)
        raw['deck'] = deck
    dna = Dna.load(deck.get('dna') or raw.get('dna'))
    for name, value in dna.palette.items():
        colour, _ = parse_color(value, '#000000')
        if str(colour) == '000000' and value.strip('#').upper() != '000000':
            problems.append(f'deck.dna.palette.{name}: "{value}" is not a hex colour')

    pages_raw = raw.get('slides') or raw.get('pages') or []
    if not isinstance(pages_raw, list):
        problems.append('slides: must be a list')
        pages_raw = []
    if not pages_raw:
        problems.append('slides: a deck needs at least one page')

    pages: list[Page] = []
    for index, page_raw in enumerate(pages_raw):
        if isinstance(page_raw, dict):
            inherited = _surface_for(page_raw, str(page_raw.get('role') or 'statement'), dna)
            if inherited:
                page_raw = dict(page_raw)
                page_raw['background'] = dict(page_raw.get('background') or {})
                page_raw['background']['color'] = inherited
                pages_raw[index] = page_raw
        page = _norm_page(page_raw, index, base_dir, problems)
        if page is not None:
            pages.append(page)

    ids = [page.id for page in pages]
    duplicates = {value for value in ids if ids.count(value) > 1}
    for duplicate in duplicates:
        problems.append(f'slides: duplicate page id "{duplicate}"')

    if problems:
        raise SpecError(problems)

    spec = Spec(
        dna=dna,
        pages=pages,
        title=str(deck.get('title') or raw.get('title') or ''),
        subtitle=str(deck.get('subtitle') or ''),
        raw=raw,
        base_dir=base_dir,
        dna_overridden=dna_overridden,
        font_substituted=font_substituted,
    )
    # A deck may name the content graph it renders. Silently ignoring a bad path
    # would make every figure fall back to "no values" and every check pass on an
    # empty set, so a declared-but-unreadable graph is a spec problem.
    content_path = deck.get('content') or raw.get('content')
    if content_path:
        from .content import load_content, ContentError
        candidate = str(content_path)
        if not os.path.isabs(candidate):
            candidate = os.path.normpath(os.path.join(base_dir, candidate))
        if not os.path.exists(candidate):
            problems.append(f'deck.content: file not found: {candidate}')
        else:
            try:
                graph = load_content(candidate)
                spec.graph = graph
                spec.raw = dict(spec.raw)
            except ContentError as error:
                problems.append('deck.content: the content graph is invalid: '
                                + '; '.join(error.problems[:4]))
    # Composition runs *before* palette resolution: composed blocks carry palette
    # *names* ("accent", "muted") exactly like hand-written layers, so the single
    # resolution pass at the end covers both without a second mechanism.
    for page in spec.pages:
        _expand_composition(page, dna, base_dir, problems, spec.graph)
    if problems:
        raise SpecError(problems)
    # Furniture is settled *after* composition, not before: a composed page emits its
    # own footer into `layers`, so a pass that ran at `_norm_page` time would move the
    # hand-placed ones and leave the composed ones where the strategy put them. This
    # is the one place where every page's element list is final and still mutable.
    for page in spec.pages:
        _settle_furniture(page, dna)
    # Type voice, applied here for the same reason: this is the first moment every
    # size is known. Doing it in `write_text` alone would make the *rendered* type
    # disagree with the size the audit measures, and the audit measures the spec.
    for page in spec.pages:
        _settle_sizes(page, dna)
    # Overset type is separated *last*, because it needs the settled sizes and the
    # measured widths — the two things that only exist now. See `_settle_overset`.
    for page in spec.pages:
        _settle_overset(page, dna)
    # **And then the page is asked to reach its own frame.**
    #
    # This is the last geometry pass, after every size and every box is final, because
    # it is the only one whose input is "where does the ink actually end". R19 measured
    # 61 of 99 pages with a dead band over 12% of the page height, and not one of them
    # was a content problem: a `field` page with `distribute: False`, or any page whose
    # bands are shorter than its frame, packed from the top and returned. See
    # `fill` for why the answer is distribution and not a bigger type size.
    #
    # **It runs on `raw['layers']`, and the elements are rebuilt from it afterwards.**
    #
    # A `Page` holds one page twice: `page.elements` are `Element` objects built by
    # `_norm_element`, and `page.raw['layers']` are the dicts they were built from. The
    # two do not share objects — measured on p12, `identity-shared count: 0` — and the
    # builder renders `raw` while the audit measures the element. A pass that writes one
    # side produces a page that renders correctly and *audits as unchanged*, which is
    # the split R12 named as "the rendered page and the measured page disagree by
    # exactly the amount it fixed". So the geometry pass writes `raw['layers']`, and the
    # element list is reconstructed from it: one source, one rebuild.
    for page in spec.pages:
        layers = list(page.raw.get('layers') or [])
        record = fill.apply_to_page(page, layers=layers, dna=dna)
        page.raw['layers'] = layers
        if record.get('moved') or record.get('groundEmitted'):
            page.elements = []
            for index, layer in enumerate(layers):
                element = _norm_element(layer, index, base_dir, problems,
                                        f'{page.label()}.layers[{index}]')
                if element is not None:
                    page.elements.append(element)
            # **A page that now carries a ground is painted on that ground.**
            #
            # `apply_to_page` re-settles the page's type for the field it painted and
            # records the pair (`groundInk` / `field`). But `_page_surface` — which is what
            # `resolve_spec_palette` measures every colour against — reads the page's
            # *background*, and a ground is a layer, not a background. So the pass that had
            # just been told "this page is now red" went on adapting type for cream:
            # `data-report p02-thesis` shipped a `#F2EAD8` label being "corrected" to
            # `#161310` for a `#F2EAD8` room, and the audit measured **2.89:1** on a page
            # whose ground had already recorded the right answer.
            #
            # The field belongs in the page's background, which is the one place every
            # later pass already looks. `groundDeclared` is left as the audit's record.
            ground = next((layer for layer in layers
                           if isinstance(layer, dict) and layer.get('ground')), None)
            if ground is not None:
                field = (ground.get('fill') or {}).get('color')
                if isinstance(field, str) and field.startswith('#'):
                    page.background = dict(page.background or {})
                    page.background['color'] = field
    resolve_spec_palette(spec)
    return spec
