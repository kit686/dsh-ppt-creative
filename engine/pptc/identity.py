"""Identity: a deck's visual voice, derived from what the deck is about, and *allocated*
so that a set of decks is provably distinct.

**The failure this exists to answer.** R20 shipped nine decks and the Director's verdict was
one sentence: `九本同面孔` — same cream ground, same rust accent, same serif display, same
small ridge, same big number. Measured: 29 of 36 deck pairs were under ΔE 25, and
`data-report × fifth-subject` were **0.35** apart — two decks a reader cannot tell apart.

The engine had no mechanism that could have prevented it. `artdirection.resolve` picks one of
six prototypes from a *brief*, and every blind deck was written by passing a similar brief, so
every deck landed on `science-journal`'s paper-and-sienna. A palette is not a voice; six
prototypes for a corpus of nine decks is a menu, not an identity.

**What this module does differently, in three parts.**

1. **A voice is derived from meaning.** Each entry names the *subject matter* it belongs to
   (`semantics`), and the derivation scores a deck's own words against those. A deck about
   water allocation gets a cool wet room because the topic says so, not because it drew
   prototype #4.
2. **Distinctness is allocated, not hoped for.** `allocate()` takes every deck's topic at once
   and solves the assignment so that no two decks share a voice — and it *measures* the
   pairwise ΔE with `visual.delta_e` rather than asserting separation. Two decks that both
   want the cool voice get the second-closest neighbour instead, and the choice is reported.
3. **A voice carries more than colour.** Room, accent, type stack, grain, the geometry
   vocabulary and the cover composition move together, because that is what makes a reader say
   "this is one deck" rather than "this is one palette".

**Why the accent carries the separation and the room does not.** Twelve *paper* grounds cannot
be 25 ΔE apart: a light surface has almost no room on the L axis and must keep its chroma low
or it stops reading as paper. Measured (`scripts/_r21_rooms.py`): the authored twelve rooms top
out at ΔE 4.99 for their closest pair, and a synthetic search that does clear 26 returns
`#A4F5FF`, `#FFDCF6`, `#F1FFCD` — mathematically separated and unusable as rooms. So the rooms
are authored to be *rooms* (luma spread over three bands so nine decks read as nine different
lights), and the **accent** carries the pairwise separation — which is what `visual.V5`
measures anyway (`min(background ΔE, accent ΔE)`) and what a reader remembers about a deck.

The twelve accents are therefore the load-bearing table: authored pigments, measured pairwise,
**closest pair ΔE 27.32** (`scripts/_r21_accents.py`, which exits non-zero on any pair under
25). A voice names one room and one accent, and each is used exactly once in the table — so any
two voices differ on both channels by construction.

**A voice is not a template.** Two decks in `wet-mineral` share a world: a cool mineral surface,
a light grotesk, low grain, thin rules, an off-centre plate. They do not share a layout — the
voice names what may exist, and `compose` still decides where it goes.

Nothing here reads or writes a deck. It returns dictionaries; `apply()` grafts one into a spec's
`deck.dna` and `deck.artDirection`, which is where every consumer already looks.
"""
from __future__ import annotations

import math

# ---------------------------------------------------------------------- rooms ---
#
# Authored surfaces, each measured for the contrast its own ink gets. `night` rooms are dark,
# `stone` rooms are mid, `paper` rooms are light. (Pairwise room ΔE is *not* the separation
# channel — see the module docstring — so the rooms are chosen to be rooms.)
ROOMS: dict[str, dict] = {
    'night-cyan':     {'bg': '#08141C', 'ink': '#E8EEF1', 'kind': 'night'},
    'night-oxide':    {'bg': '#1A0F0B', 'ink': '#EFE4DA', 'kind': 'night'},
    'night-forest':   {'bg': '#0F1A10', 'ink': '#E6EBE3', 'kind': 'night'},
    'slate-graphite': {'bg': '#15171A', 'ink': '#EAEBEC', 'kind': 'night'},
    'stone-warm':     {'bg': '#3A332B', 'ink': '#F1EBE1', 'kind': 'stone'},
    'stone-cool':     {'bg': '#2E3A40', 'ink': '#E9EFF1', 'kind': 'stone'},
    'paper-cream':    {'bg': '#F2EAD8', 'ink': '#161310', 'kind': 'paper'},
    'paper-mist':     {'bg': '#E4EBEE', 'ink': '#0C1418', 'kind': 'paper'},
    'paper-blush':    {'bg': '#F3E4DA', 'ink': '#170F0C', 'kind': 'paper'},
    'paper-lilac':    {'bg': '#E6E1EC', 'ink': '#120F16', 'kind': 'paper'},
    'paper-sage':     {'bg': '#E3E8DA', 'ink': '#12160E', 'kind': 'paper'},
    'paper-chalk':    {'bg': '#EFEDE6', 'ink': '#141311', 'kind': 'paper'},
}

# The accents, measured. This table *is* the separation, so a voice may not invent an accent:
# it names one of these, and the twelve voices below use each exactly once.
ACCENTS: dict[str, str] = {
    'ember':     '#C2410C',
    'madder':    '#8C1F28',
    'magenta':   '#B0186E',
    'violet':    '#6A3FB5',
    'cobalt':    '#1F4FA8',
    'abyss':     '#12636E',
    'mist':      '#4FA8C4',
    'pine':      '#1B5E3C',
    'olive':     '#6B7412',
    'ochre':     '#B8860B',
    'clay':      '#8A5230',
    'aubergine': '#52243F',
}

# ---------------------------------------------------------------------- voices ---
#
# Twelve voices over twelve rooms and twelve accents, both used once each. A voice is a
# complete art direction in the sense `artdirection.PROTOTYPES` means it: typography, colour,
# geometry, light, decoration, composition, mood, continuity, and what it must never do.

VOICES: dict[str, dict] = {
    'wet-mineral': {
        'label': '湿矿冷光',
        'room': 'paper-mist', 'accent': 'abyss',
        'semantics': ('水', '流域', '库', '河', '温', '雨', '湿', '冷', '海', '湖', '气候',
                      'water', 'river', 'basin', 'rain', 'lake', 'climate', 'season'),
        'fonts': {'display': 'HarmonyOS Sans SC', 'headline': 'HarmonyOS Sans SC',
                  'body': 'Source Han Serif SC', 'data': 'HarmonyOS Sans SC',
                  'label': 'Source Code Pro', 'caption': 'Source Code Pro'},
        'grain': 0.03,
        'light': '水下散射：光从画面外侧透过一层介质，边缘比中心亮',
        'continuity': ['全部图形用同一套等深间距', '冷色只出现在量级与水位上', '纸面带极轻的青'],
        'avoid': ['暖橙', '硬投影', '圆角卡片', '居中对称'],
        'imageStyle': 'underwater mineral light, cool cyan-grey palette, soft caustics, '
                      'wide depth, no text, no logo',
    },
    'dye-earth': {
        'label': '土染沉色',
        'room': 'paper-blush', 'accent': 'madder',
        'semantics': ('染', '色', '织', '布', '丝', '棉', '媒', '匠', '手', 'craft', 'dye',
                      'cloth', 'silk', 'colour', 'colour', 'fabric', 'wood'),
        'fonts': {'display': 'Source Han Serif SC', 'headline': 'Source Han Serif SC',
                  'body': 'Source Han Serif SC', 'data': 'Source Han Serif SC',
                  'label': 'Source Code Pro', 'caption': 'Source Han Serif SC'},
        'grain': 0.08,
        'light': '侧向自然光穿过纤维，暗部有材质，不做纯黑',
        'continuity': ['所有色块都带同一层布纹', '红只用于染色结果', '标题不居中'],
        'avoid': ['冷灰', '发光', '等宽大标题', '网格线'],
        'imageStyle': 'macro textile fibre, natural raking light, saturated madder and iron '
                      'dyes, visible weave, no text, no logo',
    },
    'rail-oxide': {
        'label': '铁道锈色',
        'room': 'paper-cream', 'accent': 'ember',
        'semantics': ('轨道', '铁', '车', '通勤', '线', '站', '里程', 'rail', 'train',
                      'transit', 'metro', '运', '客流'),
        'fonts': {'display': 'Noto Sans SC', 'headline': 'Noto Sans SC',
                  'body': 'MiSans', 'data': 'Noto Sans SC',
                  'label': 'Source Code Pro', 'caption': 'MiSans'},
        'grain': 0.045,
        'light': '阴天平光，金属只靠明度分层，不反光',
        'continuity': ['刻度只沿水平轴出现', '锈红只用于判断句', '每页有一条贯通横线'],
        'avoid': ['柔光', '圆角', '渐变紫', '居中标题'],
        'imageStyle': 'weathered railway infrastructure, overcast flat light, iron oxide and '
                      'concrete, long perspective, no text, no logo',
    },
    'lexicon-graphite': {
        'label': '辞书石墨',
        'room': 'paper-lilac', 'accent': 'aubergine',
        'semantics': ('词', '典', '版', '删', '语', '字', '义', '编', 'lexicon', 'dictionary',
                      'word', 'edition', '校', '勘', '释义'),
        'fonts': {'display': 'STZhongsong', 'headline': 'STZhongsong',
                  'body': 'STSong', 'data': 'Source Code Pro',
                  'label': 'Source Code Pro', 'caption': 'STSong'},
        'grain': 0.02,
        'light': '无光：纸面自发光，靠字重与缩进分层',
        'continuity': ['正文严格两栏', '删除线只出现在被删词上', '页脚用等宽小字'],
        'avoid': ['满版黑', '大色块', '发光', '图标'],
        'imageStyle': 'old dictionary pages, raking window light, letterpress texture, '
                      'desaturated ink on rag paper, no text, no logo',
    },
    'night-transit': {
        'label': '夜班车暗场',
        'room': 'night-oxide', 'accent': 'clay',
        'semantics': ('末班', '夜', '收口', '班次', '灯', '候', 'night', 'last', 'shift',
                      '班', '末'),
        'fonts': {'display': 'HarmonyOS Sans SC', 'headline': 'HarmonyOS Sans SC',
                  'body': 'MiSans', 'data': 'Source Code Pro',
                  'label': 'Source Code Pro', 'caption': 'MiSans'},
        'grain': 0.06,
        'light': '单点钠灯，其余全暗，边缘有暖色轮廓光',
        'continuity': ['暖光只出现在一处', '暗场页不留白边', '时刻表永远右对齐'],
        'avoid': ['纸白底', '多色', '柔和渐变', '居中'],
        'imageStyle': 'empty night platform, single sodium lamp, long exposure, deep blacks, '
                      'amber rim light, no text, no logo',
    },
    'ridge-ink': {
        'label': '山脊墨线',
        'room': 'paper-chalk', 'accent': 'ochre',
        'semantics': ('山', '脊', '岭', '路', '县', '村', '叙', '故', 'mountain', 'ridge',
                      'county', 'story', 'essay', '风', '石', '铁路'),
        'fonts': {'display': 'STZhongsong', 'headline': 'STZhongsong',
                  'body': 'Source Han Serif SC', 'data': 'Source Han Serif SC',
                  'label': 'Source Code Pro', 'caption': 'Source Han Serif SC'},
        'grain': 0.07,
        'light': '清晨侧逆光，山脊线亮、谷底暗',
        'continuity': ['等高线永远是同一间距', '照片必须出血一侧', '红只出现在路线与判断'],
        'avoid': ['等宽大标题', '图表线', '冷灰', '居中对称'],
        'imageStyle': 'mountain ridge at dawn, backlit mist, layered silhouettes, muted warm '
                      'earth palette, no text, no logo',
    },
    'protocol-violet': {
        'label': '协议紫电',
        'room': 'night-cyan', 'accent': 'violet',
        'semantics': ('缓存', '一致', '协议', '核', '写', '读', '延迟', 'cache', 'coherence',
                      'protocol', 'core', 'latency', '状态', '状态机', '并发', '锁'),
        'fonts': {'display': 'Noto Sans SC', 'headline': 'Noto Sans SC',
                  'body': 'MiSans', 'data': 'Source Code Pro',
                  'label': 'Source Code Pro', 'caption': 'Source Code Pro'},
        'grain': 0.015,
        'light': '体积光穿过网格，只照亮结构线，不照亮面',
        'continuity': ['所有边同向同粗细', '紫只用于结构性元素', '坐标标签只在图上'],
        'avoid': ['纸面纹理', '衬线', '暖橙大面积', '手绘'],
        'imageStyle': 'abstract isometric data structure, volumetric violet light, matte '
                      'graphite planes, deep black void, no text, no logo',
    },
    'wage-ash': {
        'label': '工价暗紫',
        'room': 'slate-graphite', 'accent': 'magenta',
        'semantics': ('工', '价', '资', '薪', '费', '账', '税', '补', 'wage', 'price',
                      'cost', 'fee', 'subsidy', '钱', '额', '成本'),
        'fonts': {'display': 'Noto Sans SC', 'headline': 'Noto Sans SC',
                  'body': 'MiSans', 'data': 'Noto Sans SC',
                  'label': 'Source Code Pro', 'caption': 'MiSans'},
        'grain': 0.025,
        'light': '正上方平光，靠灰阶而不是阴影区分层次',
        'continuity': ['所有金额右对齐同一栏', '洋红只用于差额', '每页一条基线'],
        'avoid': ['满版照片', '发光', '圆角', '手写体'],
        'imageStyle': 'flat top light on paper ledgers, stacked documents, grey tonal steps, '
                      'no text, no logo',
    },
    'thermal-arc': {
        'label': '热工弧线',
        'room': 'stone-cool', 'accent': 'mist',
        'semantics': ('热', '温', '度', '焓', '功率', '能', '能耗', 'heat', 'thermal',
                      'power', 'energy', '瓦', '焦', '热'),
        'fonts': {'display': 'HarmonyOS Sans SC', 'headline': 'HarmonyOS Sans SC',
                  'body': 'MiSans', 'data': 'HarmonyOS Sans SC',
                  'label': 'Source Code Pro', 'caption': 'MiSans'},
        'grain': 0.035,
        'light': '热源自内向外辐射，中心过曝、边缘转冷',
        'continuity': ['色阶永远从冷到暖单向', '弧线只表示量随时间的积累', '标题压在冷端'],
        'avoid': ['纯黑白', '圆角卡片', '居中', '无刻度的色块'],
        'imageStyle': 'thermal imaging aesthetic, cyan-to-cool gradient, glowing contour '
                      'bands, dark surround, no text, no logo',
    },
    'civic-slate': {
        'label': '市政石板',
        'room': 'paper-sage', 'accent': 'cobalt',
        'semantics': ('政策', '治理', '法', '规', '城市', '公共', '部门', 'policy',
                      'governance', 'law', 'civic', '决策', '委员会', '监管'),
        'fonts': {'display': 'Noto Sans SC', 'headline': 'Noto Sans SC',
                  'body': 'Noto Sans SC', 'data': 'Noto Sans SC',
                  'label': 'Source Code Pro', 'caption': 'Noto Sans SC'},
        'grain': 0.012,
        'light': '北向天光，无阴影，材质是哑光石板',
        'continuity': ['条款永远左对齐带编号', '蓝只用于权威陈述', '页眉有横线'],
        'avoid': ['衬线标题', '暖色', '手绘', '不对称旋转'],
        'imageStyle': 'brushed slate and glass civic facade, overcast north light, cool grey '
                      'mineral surfaces, no text, no logo',
    },
    'specimen-amber': {
        'label': '标本沉绿',
        'room': 'stone-warm', 'accent': 'olive',
        'semantics': ('研', '实验', '样', '标本', '测', '证据', '显', '微', 'science',
                      'experiment', 'sample', 'research', 'evidence', '试', '配比'),
        'fonts': {'display': 'STZhongsong', 'headline': 'STZhongsong',
                  'body': 'Source Han Serif SC', 'data': 'Source Code Pro',
                  'label': 'Source Code Pro', 'caption': 'Source Han Serif SC'},
        'grain': 0.05,
        'light': '实验室环形光，无方向，标本边缘有微弱透光',
        'continuity': ['每个图版都有编号与比例尺', '橄榄绿只用于被观察的对象', '来源行带细线'],
        'avoid': ['全屏黑底', '发光', '无刻度的图', '圆角'],
        'imageStyle': 'specimen under laboratory ring light, resin inclusions, macro clarity, '
                      'warm stone surround, no text, no logo',
    },
    'grid-cyan': {
        'label': '网格林青',
        'room': 'night-forest', 'accent': 'pine',
        'semantics': ('设', '计', '系统', '框', '层', '版', 'design', 'system', 'grid',
                      'layout', 'framework', '组件', '规范', '结构'),
        'fonts': {'display': 'HarmonyOS Sans SC', 'headline': 'HarmonyOS Sans SC',
                  'body': 'MiSans', 'data': 'Source Code Pro',
                  'label': 'Source Code Pro', 'caption': 'MiSans'},
        'grain': 0.01,
        'light': '无方向平光，一切靠对齐关系阅读',
        'continuity': ['所有编组对齐同一栅格', '青绿只用于编号与结构线', '永不居中'],
        'avoid': ['居中标题', '圆角', '渐变', '投影'],
        'imageStyle': 'flat geometric still life, deep green and graphite, hard edges, '
                      'no shadow, no text, no logo',
    },
}

VOICE_NAMES = tuple(VOICES)

# ------------------------------------------------------------- complete the preset ---
#
# **Every voice must answer every role, or the preset is not usable.**
#
# Measured before this block existed: all twelve voices declared exactly six families
# (`display / headline / body / data / label / caption`), and `dna_of` hands that dict
# straight to `out['fonts']`. So on a voice-derived deck, a layer that wrote
# `font: "mono"` — which the skill itself shows, and which every data page wants — resolved
# to nothing. `audit._check_font_installed` skips a role name it cannot resolve, so nothing
# was reported; the renderer simply fell back. The deck looked fine and its type was not the
# type the voice asked for.
#
# Filling it here rather than typing 36 more literals above, because a rule that lives in
# code cannot drift away from the data it protects. `test/test_identity_preset.py` asserts
# the result: every voice, every role, a family that is actually installed.
_ROLE_COMPLETION = {'serif': 'Source Han Serif SC', 'mono': 'Source Code Pro'}
for _name, _voice in VOICES.items():
    _voice['fonts'].setdefault('subheading', _voice['fonts']['headline'])
    for _role, _family in _ROLE_COMPLETION.items():
        _voice['fonts'].setdefault(_role, _family)
del _name, _voice, _role, _family

# ---------------------------------------------------------------- period evidence ---
#
# **An accent is a material, and a material belongs to a century.**
#
# The Director's R22 finding is one line: 「身份语义错配（1450 行会×品红）」. The allocator
# was not wrong about the *lexicon* — the sixth subject's own words are 工钱, 工价, 账, 费,
# so `wage-ash` scored highest and `magenta` came with it. What no term in the scoring
# could see is that magenta is an aniline dye from 1856, and the deck is about a guild
# whose charter was written in 1451. The voice was chosen by *what the material talks
# about* and never by *when it is*.
#
# So the palette table is split by the evidence a pigment carries. The twelve pigments are
# grouped by what they are historically: earth, mineral and vegetable pigments existed
# before industrial chemistry; aniline and synthetic pigments did not. A deck whose own
# text dates itself before `INDUSTRIAL_YEAR` prefers a pigment that could have been in the
# room, and a deck that is about now is free to use anything.
#
# This is a *preference* with a stated tiebreak, not a gate: a pre-1900 deck whose only
# free voice is synthetic still gets it, and the record says `periodFallback: True` so the
# mismatch is printed rather than hidden. R21 had no way to say either sentence.
INDUSTRIAL_YEAR = 1856

PIGMENT_PERIOD: dict[str, str] = {
    # A pigment that could be ground, dug or boiled before industrial chemistry.
    'ember': 'earth', 'madder': 'earth', 'ochre': 'earth', 'clay': 'earth',
    'olive': 'earth', 'pine': 'earth', 'abyss': 'earth', 'graphite': 'earth',
    # A pigment that needs a factory.
    'magenta': 'aniline', 'violet': 'aniline', 'cobalt': 'mineral',
    'mist': 'mineral', 'aubergine': 'mineral',
}

# Words that date a material. A year before `INDUSTRIAL_YEAR` in the deck's own text is the
# strongest signal; these catch a deck that never prints its date but says what it is.
HISTORICAL_WORDS = ('行会', '学徒', '章程', '账簿', '手稿', '刻版', '活字', '拓片',
                    '芬尼', '先令', 'guild', 'apprentice', 'charter', 'ledger',
                    'manuscript', 'woodcut', 'medieval', 'century')
MODERN_WORDS = ('缓存', '协议', '算法', '指标', '增速', '同比', 'stats', 'cache',
                'protocol', 'dashboard', 'kpi')


# The separation the set is built to, in CIE76 ΔE. V5 asks for 25; the accents clear 27.32, so
# a set allocated by this module passes V5 by construction rather than by luck.
MIN_COVER_FAMILIES = 3
MIN_ACCENT_FAMILIES = 3


def period_of(text: str) -> dict:
    """Which century the material says it is in, from its own words. Evidence, printed.

    Two readings, cheapest first:

    ``year``     the earliest four-digit year in the text, if it is a plausible one. A deck
                 about a guild charter of 1451 states it; nothing has to infer it.
    ``words``    a historical vocabulary (`HISTORICAL_WORDS`), counted against a modern one
                 (`MODERN_WORDS`). A deck that never prints a date still says 行会.

    Returns `{'era': 'historical' | 'modern' | 'unknown', 'evidence': [...], 'year': int}`.
    **`unknown` is a real answer**: most decks do not date themselves, and a period claim
    invented for them would be a mismatch of its own.
    """
    lowered = str(text or '').lower()
    # **A page count is not a date, and the first version read it as one.**
    #
    # `re.findall(r'\b(1[0-9]{3}|20[0-9]{2})\b')` on a dictionary deck found 1420 — from
    # 「一册 1420 页」 — and declared the deck historical on the strength of a page count.
    # The same reading dated the transit report to 1094 (「补贴 1094 亿元」) and the county
    # essay to 1147. Three of eight decks were misfiled by a number that measures book
    # length, money and population.
    #
    # So a candidate year has to be a *year*, and the test is the unit that follows it: a
    # four-digit run immediately before 页/元/亿/万/公里/人/条/项 is a quantity. The years
    # this project's decks actually state — 1450, 1451, 1463, 1470, 1488, 1958, 2015, 2024 —
    # carry 年 or a bare year context, which is the distinction that separates them.
    UNITS = '页元亿万人条项次公里米吨度册字条'
    years = []
    for match in __import__('re').finditer(r'(1[0-9]{3}|20[0-9]{2})', lowered):
        start, end = match.start(), match.end()
        # **A digit on either side means this is not a year, it is a substring.**
        #
        # The first guard compared `head.rstrip()[-1:].isdigit()` on a *three-character
        # slice*, so 「2024 年运营里程 12160 公里」 passed it: the slice was `' 1'`, whose
        # last character is a space, and 1216 was accepted from the middle of 12160. A
        # boundary test has to look at the character itself, not at a window that ends
        # where the number begins.
        if start and lowered[start - 1].isdigit():
            continue
        if end < len(lowered) and lowered[end].isdigit():
            continue
        # The unit may be separated by a space — 「1094 亿元」 is one quantity, and a guard
        # that only looks at the immediately next character misses every number this
        # project's copy sets with a space before its unit.
        tail = lowered[end:end + 4].lstrip()
        head = lowered[max(0, start - 3):start]
        if tail[:1] in UNITS:
            continue                      # a quantity whose value happens to be 4 digits
        if '第' in head or '共' in head:
            continue                      # 「第一版 1420」/「共 1094」
        years.append(int(match.group(1)))
    earliest = min(years) if years else None
    hits = [word for word in HISTORICAL_WORDS if word.lower() in lowered]
    modern = [word for word in MODERN_WORDS if word.lower() in lowered]
    if earliest is not None and earliest < INDUSTRIAL_YEAR:
        return {'era': 'historical', 'year': earliest,
                'evidence': [f'the text dates itself to {earliest}'] + hits[:4]}
    if earliest is not None and earliest >= INDUSTRIAL_YEAR and not hits:
        return {'era': 'modern', 'year': earliest,
                'evidence': [f'the text dates itself to {earliest}']}
    if len(hits) > len(modern):
        return {'era': 'historical', 'year': earliest,
                'evidence': [f'{len(hits)} historical terms: {", ".join(hits[:4])}']}
    if modern:
        return {'era': 'modern', 'year': earliest,
                'evidence': [f'{len(modern)} modern terms: {", ".join(modern[:4])}']}
    return {'era': 'unknown', 'year': earliest,
            'evidence': ['the material does not date itself']}


def period_conflict(name: str, period: dict) -> bool:
    """Does this voice's pigment contradict the material's own date?

    **A boolean, not a penalty, and that is a decision about method rather than taste.**
    The first version subtracted a fixed 1.5 from a conflicting voice's score, and the
    sixth subject still chose `wage-ash` — its lexical fit (16) beat an earth-pigment
    voice's 12 by more than 1.5. Raising the constant until magenta lost would have been
    `_r21_probe_*`'s oldest failure: a number swept until one deck happens to pass.

    The honest statement is not "a conflict costs 1.5 points"; it is **"a pigment that
    could not exist in this century is not this deck's pigment, unless nothing else is
    free"**. That is an ordering, so it is encoded as one: period compatibility is the
    primary key and lexical fit the secondary, and the allocator falls back to a
    conflicting voice only when the alternative is no voice — and says so.
    """
    if (period or {}).get('era') != 'historical':
        return False
    return PIGMENT_PERIOD.get(VOICES[name]['accent'], 'mineral') != 'earth'


def palette_of(name: str) -> dict:
    """The complete semantic palette a voice implies, derived from its room and accent.

    Every derived slot is computed, never invented: `muted` is the ink/paper midpoint,
    `smoke` the seven-percent shade the older prototypes used, `cool` the accent rotated
    toward cyan, `blood` the accent darkened. So a voice cannot ship a palette with a slot
    that disagrees with its own room, which is what `artdirection.complete_palette` exists to
    prevent one layer up.

    **`accentOnSurface` is the accent at a luminance that *reads* on this room, and it is a
    separate slot on purpose.** The pigment is chosen to be distinct from the other eleven
    (that is the set's separation); its readability on a given room is a *second* question
    and, for a saturated dark pigment on a near-black night room, the answer is no — `#8A5230`
    on `#1A0F0B` is 2.98:1. Forcing the pigment to clear 4.5 would collapse the pairwise ΔE
    back to what R20 had, which is the trade this round must not make. So the pigment stays
    the pigment and `accentOnSurface` carries the legible version — hue preserved, luminance
    bought, exactly what `compose._accent` does at draw time. Pages that name `accent` get the
    first; small type that names `accentOnSurface` gets the second.
    """
    from .common import contrast_ratio, mix, relative_luminance

    voice = VOICES[name]
    room = ROOMS[voice['room']]
    background, ink = room['bg'], room['ink']
    accent = ACCENTS[voice['accent']]
    dark = relative_luminance(background) < 0.35
    readable = accent
    # **A mid-grey room is the one case where the direction has to be measured.** Mixing a
    # pigment toward white on `#8A8079` tops out at 3.86:1 (white itself is barely lighter than
    # the room) while mixing it *down* reaches 4.73:1 — so "toward the far end of the room"
    # cannot be a rule about lightness, it has to be tried both ways and the better one kept.
    # On a paper room the same code reaches black; on a night room, white.
    if contrast_ratio(readable, background) < 4.5:
        best, best_ratio = readable, contrast_ratio(readable, background)
        for target in ('#000000', '#FFFFFF'):
            for step in range(1, 15):
                candidate = mix(accent, target, step * 0.07)
                ratio = contrast_ratio(candidate, background)
                if ratio > best_ratio:
                    best, best_ratio = candidate, ratio
                if ratio >= 4.5:
                    break
        readable = best
    return {
        'ink': background if dark else ink,
        'paper': ink if dark else background,
        'accent': accent,
        # **The quiet grey is derived to *pass*, not to look quiet.** A 0.55 mix lands at
        # 3.88:1 on a cream room — below the 4.5 body floor — and every composer that asks
        # for `muted` then relies on `_legible` to walk it somewhere else. Deriving it so it
        # clears the floor on *its own* room (0.68 on paper, 0.55 on night, where the mix
        # already reads) means a caption asking for `muted` gets a readable grey on the first
        # try instead of a repair. On the two mid-grey rooms no mix of the room's own ink can
        # reach 4.5 (a mid grey has nowhere to go), so those take the room's darkest end.
        'muted': (mix(background, ink, 0.68) if not dark
                  else mix(background, ink, 0.62)) if contrast_ratio(
                      mix(background, ink, 0.68 if not dark else 0.62), background) >= 4.5
        else (ink if contrast_ratio(ink, background) >= 4.5 else (background if dark else ink)),
        'ash': (mix(background, ink, 0.68) if not dark
                else mix(background, ink, 0.62)),
        'cool': mix(accent, '#2B7FD4' if not dark else '#7FD2FF', 0.5),
        'smoke': mix(background, ink, 0.07),
        'blood': mix(accent, '#000000', 0.28),
        'chalk': mix(ink, background, 0.14),
        'accentOnSurface': readable,
        'surface': background,
        'onSurface': ink,
    }




# ------------------------------------------------------------------- scoring ---
def _score(voice: dict, text: str, *, emphasis: str = '') -> tuple[float, list[str]]:
    """How well a voice's subject matter matches a deck's own words.

    A CJK term is denser than a Latin one — two characters carry a subject — so one CJK hit
    weighs the same as a Latin word of twice its length. This is a *matching* rule, not a
    tuned threshold.

    **A title is worth more than a sentence, and R22 measured why.** With every deck scored
    on its full content graph, `seasonal-basin` — a deck about 流域 and 水库 — tied at 10.0
    between `wet-mineral` (水, 流域, 库, 河, 温) and `wage-ash` (价, 账, 补, 额, 成本), because
    a water-allocation report also talks about prices. The tiebreak then fell to alphabetical
    order and the deck became 工价暗紫. What the scoring could not see is that the *title* is
    「水权的分配」 and the price words are evidence inside it.

    So ``emphasis`` (the deck's title and subtitle) is scored twice: a term in the name the
    author gave the deck is a claim about its subject, and a term in one of forty body
    sentences is a detail of it. That is a statement about what a title *is*, not a weight
    swept until one deck lands the right way.
    """
    lowered = str(text or '').lower()
    named = str(emphasis or '').lower()
    hits = []
    score = 0.0
    for word in voice['semantics']:
        if not word:
            continue
        weight = 2.0 if any('\u4e00' <= char <= '\u9fff' for char in word) else 1.5
        found = word.lower() in lowered
        in_name = bool(named) and word.lower() in named
        if found or in_name:
            hits.append(word + ('*' if in_name else ''))
            score += weight * (2.0 if in_name else 1.0)
    return score, hits


def derive(topic: str, *, taken: list[str] | None = None, seed: str = '',
           emphasis: str = '') -> dict:
    """Choose a voice for one deck's topic, avoiding the voices already taken.

    ``taken`` is the list of voice names the other decks in this set already own. The rule is
    the allocator's: the highest-scoring free voice wins, and a voice already taken is skipped
    even when it scores highest — because two decks of one corpus sharing a voice is exactly
    the defect (ΔE 0.35) this module was written for. When every voice a topic could want is
    taken, the highest-scoring free *neighbour* is used, and `fallback` names the intent it
    could not honour.
    """
    taken = [name for name in (taken or []) if name in VOICES]
    period = period_of(topic)
    scored = []
    for name, voice in VOICES.items():
        score, hits = _score(voice, topic, emphasis=emphasis)
        scored.append({'voice': name, 'score': round(score, 2), 'hits': hits,
                       'periodConflict': period_conflict(name, period)})
    # **The same rule `allocate` uses, applied to a single deck.** A deck loaded on its own
    # never calls the allocator, so a period conflict that the set-wide assignment would
    # have removed has to be removed here too — otherwise `sixth-subject` derived `wage-ash`
    # in isolation and `grid-cyan` in the set, which is two answers to one question
    # depending on who asked. One voice for one deck, whichever entry point is used.
    signalled = [row for row in scored if row['score'] > 0]
    if signalled and any(not row['periodConflict'] for row in signalled):
        for row in signalled:
            if row['periodConflict']:
                row['periodFallback'] = True
    # A stable tiebreak, so the same topic always gets the same voice: the seed is the deck's
    # own title, summed to a small integer. Deterministic, and not a random choice.
    offset = sum(ord(char) for char in str(seed or topic)) % len(VOICES)
    scored.sort(key=lambda row: (bool(row.get('periodFallback')), -row['score'],
                                 (VOICE_NAMES.index(row['voice']) - offset) % len(VOICES)))
    want = scored[0]['voice'] if scored else VOICE_NAMES[0]
    free = [row for row in scored if row['voice'] not in taken]
    chosen = free[0] if free else scored[0]
    return {
        'voice': chosen['voice'],
        'label': VOICES[chosen['voice']]['label'],
        'room': VOICES[chosen['voice']]['room'],
        'accent': VOICES[chosen['voice']]['accent'],
        'score': chosen['score'],
        'hits': chosen['hits'],
        'wanted': want,
        'fallback': bool(chosen['voice'] != want),
        'period': period,
        'periodConflict': bool(chosen.get('periodConflict')),
        'rejectedForPeriod': [row['voice'] for row in scored
                              if row.get('periodFallback')],
        'ranking': scored,
        'taken': taken,
    }


def allocate(topics: dict[str, str]) -> dict:
    """Assign one distinct voice per deck, maximising total fit, and measure the result.

    ``topics`` maps a deck key to the words that describe it (title plus its content's subject
    lines). The assignment is greedy over the *whole* set — highest-confidence pair first —
    which is the same order a person would use and is stable under input order.

    Returns ``{'assigned': {key: row}, 'separation': ..., 'setWide': ...}`` where `setWide`
    answers V5's three readings from the assignment rather than from the rendered decks.
    """
    from .visual import accent_family, delta_e

    pairs = []
    # A caller may pass `{'text': ..., 'emphasis': ...}` per deck, or a bare string. The
    # title is the author's own claim about the subject; see `_score`'s `emphasis`.
    def _split(value):
        if isinstance(value, dict):
            return str(value.get('text') or ''), str(value.get('emphasis') or '')
        return str(value or ''), ''

    periods = {key: period_of(_split(text)[0] + ' ' + _split(text)[1])
               for key, text in topics.items()}
    for key, text in topics.items():
        body, name = _split(text)
        for voice_name, voice in VOICES.items():
            score, hits = _score(voice, body + ' ' + name, emphasis=name)
            conflict = period_conflict(voice_name, periods[key])
            pairs.append({'key': key, 'voice': voice_name, 'score': score,
                          'periodConflict': conflict, 'hits': hits})
    pairs.sort(key=lambda row: (-row['score'], row['key'], row['voice']))

    # **The period is a tiebreak among plausible voices, not a blanket override.**
    #
    # Two versions were tried before this one, and both failed in opposite directions.
    #
    # *Subtracting a fixed penalty* (1.5 per conflict) left the sixth subject with magenta
    # anyway — its lexical fit of 10 beat anything an earth pigment could offer by more
    # than the constant — and raising the constant until magenta lost would have been a
    # number swept until one deck passed.
    #
    # *Sorting period-first, as a primary key*, tilted the other way: a deck with 20 points
    # of real lexical signal on `lexicon-graphite` was demoted for the mere existence of a
    # period-clean voice scoring 0. It would have replaced every strong fit in the corpus
    # with an arbitrary earth-pigment voice, which is the opposite defect and a worse one —
    # 「不重样」 traded for 「不认字」.
    #
    # So: **among the voices that actually fit the material (score > 0), a pigment that
    # contradicts the material's date is removed from consideration.** If that leaves
    # nothing, the conflict is kept and recorded, because no voice at all is a worse
    # answer than a mismatched pigment — and the record says which happened.
    by_key: dict[str, list[dict]] = {}
    for row in pairs:
        by_key.setdefault(row['key'], []).append(row)
    for key, rows in by_key.items():
        signalled = [row for row in rows if row['score'] > 0]
        clean = [row for row in signalled if not row['periodConflict']]
        if signalled and clean:
            for row in rows:
                if row['score'] > 0 and row['periodConflict']:
                    row['periodFallback'] = True      # excluded, and said so
        rows.sort(key=lambda row: (bool(row.get('periodFallback')), -row['score'],
                                   row['voice']))

    # **The sort has to be the list that is consumed.** The first version sorted a
    # per-deck copy built in `by_key` and then iterated `pairs` — the original, unsorted
    # list — so `periodFallback` was computed, reported in nothing, and magenta won again
    # for the sixth subject exactly as before. A key that is written but not read is not a
    # rule; it is a comment with a sort attached.
    #
    # `periodFallback` rows keep their score (so the report can print what the fit *was*)
    # but are pushed behind every non-fallback row of the same deck; the global order then
    # stays "best fit first", which is what the greedy allocator needs to be stable.
    pairs = [row for rows in by_key.values() for row in rows]
    pairs.sort(key=lambda row: (bool(row.get('periodFallback')), -row['score'],
                                row['key'], row['voice']))

    assigned: dict[str, dict] = {}
    used: dict[str, str] = {}
    for row in pairs:
        if row['key'] in assigned or row['voice'] in used:
            continue
        assigned[row['key']] = {'voice': row['voice'], 'score': row['score'],
                                'periodConflict': row['periodConflict'],
                                'period': periods[row['key']], 'hits': row['hits']}
        used[row['voice']] = row['key']
    for key in topics:
        if key in assigned:
            continue
        free = [name for name in VOICES if name not in used]
        pick = free[0] if free else VOICE_NAMES[0]
        assigned[key] = {'voice': pick, 'score': 0.0, 'periodConflict': False,
                         'period': periods[key], 'hits': [],
                         'note': 'no lexical signal; assigned the first free voice'}
        used[pick] = key

    names = [(key, row['voice']) for key, row in assigned.items()]
    worst = None
    under = []
    for index, (key_a, voice_a) in enumerate(names):
        for key_b, voice_b in names[index + 1:]:
            pair = v5_pair_of(voice_a, voice_b)
            row = {'a': key_a, 'b': key_b, 'deltaE': pair['maxDeltaE'],
                   'carried': pair['carried'],
                   'backgroundDeltaE': pair['backgroundDeltaE'],
                   'accentDeltaE': pair['accentDeltaE']}
            if worst is None or row['deltaE'] < worst['deltaE']:
                worst = row
            if not pair['pass']:
                under.append(row)
    families = sorted({accent_family(ACCENTS[VOICES[name]['accent']])
                       for _key, name in names})
    covers = sorted({VOICES[name]['cover'] for _key, name in names})
    return {
        'assigned': assigned,
        'separation': {'closest': worst, 'under': under, 'pass': not under},
        'setWide': {'accentFamilies': families, 'coverFamilies': covers,
                    'pass': (not under
                             and len(families) >= MIN_ACCENT_FAMILIES
                             and len(covers) >= MIN_COVER_FAMILIES)},
    }


# --------------------------------------------------------------------- apply ---
# **A voice may only name typefaces this machine can draw.**
#
# Found on the `deck.content` path: a case whose title derived to `rail-oxide` got
# `display: Source Han Sans SC`, which is not installed here, and the audit reported
# `font-not-installed` — a **blocker** — against an author who never named that family. The
# substitution was the engine's, the penalty was the author's.
#
# The fix is not to remove those families from the voices: they are the right choice on a
# machine that has them, and the voice table is a design document. The fix is to check at
# selection time and fall back inside the same class, so a voice degrades to the nearest
# installed face instead of producing a deck that cannot render as designed.
_FONT_CLASS = {
    'display': 'sans', 'headline': 'sans', 'body': 'sans', 'data': 'sans',
    'caption': 'sans', 'serif': 'serif', 'label': 'mono', 'mono': 'mono',
}

_FONT_FALLBACK = {
    # Ordered by "closest to what the voices ask for", not by preference in the abstract.
    'sans': ('HarmonyOS Sans SC', 'MiSans', 'Noto Sans SC', 'MiSans',
             'Noto Sans CJK SC', 'PingFang SC'),
    'serif': ('Noto Serif SC', 'Source Han Serif SC', 'Songti SC', 'STSong', 'Source Han Serif SC'),
    'mono': ('Source Code Pro', 'JetBrains Mono', 'Cascadia Mono', 'Source Code Pro', 'Courier New'),
}


def _installed_families() -> set[str] | None:
    """Lower-cased installed family names, or None when the scan itself failed.

    None means "I do not know", and every caller treats it as "change nothing": a machine
    whose font directory cannot be read must not silently lose its typefaces.
    """
    try:
        from . import font_table
        families = font_table.families() or []
    except Exception:                                    # noqa: BLE001
        return None
    if not families:
        return None
    return {str(f).strip().lower() for f in families}


def _usable_fonts(fonts: dict) -> tuple[dict, dict]:
    """Swap uninstalled families for the nearest installed one in the same class.

    Returns `(fonts, substitutions)` where `substitutions` is
    `{role: {'asked': name, 'used': name}}` — the same shape `dna_of` hands to the audit, so
    there is one shape to read and not two.
    """
    installed = _installed_families()
    if installed is None:
        return dict(fonts), {}

    try:
        from . import font_table
    except Exception:                                    # noqa: BLE001
        return dict(fonts), {}

    out = dict(fonts)
    substitutions: dict[str, dict[str, str]] = {}
    for role, family in fonts.items():
        if not family:
            continue
        try:
            if font_table.resolve(str(family)):
                continue
        except Exception:                                # noqa: BLE001
            continue
        # Only substitute inside a class we understand; an unknown role is left alone so
        # `font-not-installed` can still report it rather than being papered over.
        klass = _FONT_CLASS.get(str(role))
        if not klass:
            continue
        for candidate in _FONT_FALLBACK[klass]:
            if candidate.strip().lower() in installed and font_table.resolve(candidate):
                out[role] = candidate
                substitutions[str(role)] = {'asked': str(family), 'used': candidate}
                break
    return out, substitutions


def dna_of(name: str, *, base: dict | None = None) -> dict:
    """The `deck.dna` block a voice implies, merged over whatever the spec already declares.

    **The voice wins, and that direction is the whole point.** The first version used
    `setdefault` for every slot — "a spec may override a voice" — and the result was that the
    nine decks kept their hand-written `science-journal` palettes and the allocator changed
    nothing at all (`--apply` reported `changed: False` for eight of eight). Which is the same
    defect this module exists to remove, one layer down: a voice that yields to whatever the
    author already typed is not an identity, it is a suggestion.

    So: the voice supplies every semantic slot and the room; a spec that genuinely wants a
    different value says so under `paletteOverrides` / `surfaceOverride`, and *that* wins.
    A deck with nothing declared gets exactly the voice.
    """
    voice = VOICES[name]
    room = ROOMS[voice['room']]
    out = dict(base or {})
    overrides = dict(out.get('paletteOverrides') or {})
    palette = dict(palette_of(name))
    palette.update({str(key): str(value) for key, value in overrides.items()})
    out['palette'] = palette
    # **The dna records which voice it came from.** Without this key, `scene._resolve_voice`
    # could not tell a deck that had already chosen a voice from one that had not, and
    # re-derived it from the title on every load — so a `build.py` that pinned
    # `VOICE = 'grid-cyan'` was silently overridden by whatever single-deck `derive()`
    # preferred that afternoon (measured: the sixth subject loaded as `dye-earth`, a pink
    # room with near-black bars, which is also why its bar fills came out invisible against
    # their own ground). One key, and the lock holds.
    out['voice'] = name
    out['background'] = str(out.get('surfaceOverride') or room['bg'])
    out['foreground'] = str(out.get('foregroundOverride') or room['ink'])
    fonts = dict(voice['fonts'])
    fonts.update({str(key): str(value) for key, value in (out.get('fontOverrides') or {}).items()})
    fonts, substituted = _usable_fonts(fonts)
    out['fonts'] = fonts
    if substituted:
        # Carried out of here so `audit._check_dna_overridden` can say it out loud: the
        # author is told *what* the engine changed, not just that it changed something.
        out['fontSubstituted'] = substituted
    out['grain'] = voice['grain']
    out['radius'] = 0
    out['identity'] = {'voice': name, 'label': voice['label'],
                       'room': voice['room'], 'accent': voice['accent'],
                       'roomKind': room['kind']}
    return out


def art_of(name: str) -> dict:
    """The art-direction record a voice implies — what `consistency` and the report read."""
    voice = VOICES[name]
    kind = ROOMS[voice['room']]['kind']
    return {
        'name': name,
        'label': voice['label'],
        'thesis': f'{voice["label"]}：{voice["light"]}',
        'light': voice['light'],
        'continuity': list(voice['continuity']),
        'avoid': list(voice['avoid']),
        'imageStyle': {'prefix': voice['imageStyle'],
                       'crop': 'bleed' if kind == 'night' else 'band',
                       'contrast': 'high', 'grain': voice['grain']},
        'surface': {role: ('ink' if kind == 'night' else 'paper') for role in
                    ('default', 'cover', 'data', 'minimal', 'closing', 'case', 'table',
                     'explain', 'diagram')},
        'room': voice['room'],
        'accentName': voice['accent'],
    }


def apply(spec_raw: dict, name: str) -> dict:
    """Graft a voice into a raw spec's `deck` block, in place, and return what changed."""
    deck = spec_raw.setdefault('deck', {})
    before = {'palette': dict((deck.get('dna') or {}).get('palette') or {}),
              'background': (deck.get('dna') or {}).get('background')}
    deck['dna'] = dna_of(name, base=deck.get('dna'))
    deck['art'] = art_of(name)
    deck['artDirection'] = f'{VOICES[name]["label"]}：{VOICES[name]["light"]}'
    deck['identity'] = {'voice': name, 'label': VOICES[name]['label'],
                        'room': VOICES[name]['room'], 'accent': VOICES[name]['accent'],
                        'derivedFrom': 'engine/pptc/identity.py — topic semantics + set allocation'}
    after = {'palette': deck['dna']['palette'], 'background': deck['dna']['background']}
    return {'voice': name, 'before': before, 'after': after,
            'changed': before != after}


def v5_pair_of(first: str, second: str) -> dict:
    """Two voices measured the same way: **either** channel may carry it.

    This is the same reading applied to voice *names* instead of to deck rows, so the
    allocator and the gate cannot disagree about whether an assignment is
    separated. The first version of `allocate` used `min(bg, accent)` — the rule R21 retires —
    and reported 21 failing pairs for an assignment the gate would have passed; two readers of
    one quantity, disagreeing. Imported lazily because `visual` imports `identity` for the room
    kind.
    """
    from .visual import V5_DELTA_E_MIN, delta_e

    background = delta_e(ROOMS[VOICES[first]['room']]['bg'],
                         ROOMS[VOICES[second]['room']]['bg'])
    accent = delta_e(ACCENTS[VOICES[first]['accent']],
                     ACCENTS[VOICES[second]['accent']])
    return {'backgroundDeltaE': round(background, 2), 'accentDeltaE': round(accent, 2),
            'maxDeltaE': round(max(background, accent), 2),
            'carried': ('background' if background >= V5_DELTA_E_MIN
                        else ('accent' if accent >= V5_DELTA_E_MIN else 'neither')),
            'pass': max(background, accent) >= V5_DELTA_E_MIN}


