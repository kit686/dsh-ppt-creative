"""Figures: a proposal declares what a mark means, and geometry is checked against it.

The defect this module exists to remove is narrow and fatal: on the round-5 timeline
six peaks had heights 4, 4, 5, 4, 5, 7. Those were the right numbers — the weights of
H1..H7, with H6 and H7 merged into 7 — but they were **typed into the deck file**. The
engine could measure the ridges and could not say where the numbers came from, so a
typo would have looked exactly like a fact.

A ``figure`` block therefore carries a **proposal**, not geometry:

    mark        which marks, possibly by pattern ("peak-*")
    nodes       which content nodes they stand for (["H6", "H7"])
    channel     which visual channel carries the value (height/length/angle/area)
    rule        how the value is computed from the graph
                sum(weight) | count(nodes) | number(text,n) | ratio(a,b) | const(x)
    population  the base the numbers are drawn from ("全部大模型")

Those five are mandatory; a figure missing any of them is refused
(``figure-encoding-undeclared``). ``const(x)`` is refused outright in ``encodes``
(``figure-value-typed``) because a constant is exactly the hand-typed number that
started all of this. Two marks with different ``population`` may not share a scale
(``figure-domain-mixed``) — drawing three percentages on one axis asserts they are
comparable, and if they were sampled from different groups that assertion is false.

Then the four steps run in a fixed order, and the order is the whole point:

    1. compute the values from the graph (``rule``)
    2. let ``scale_by`` map values onto geometry
    3. **read the geometry back** — measure the emitted marks and invert the scale
    4. compare against step 1; error beyond 0.5% of the domain is
       ``figure-encoding-mismatch``, reported with declared value, recovered value
       and the difference as a share of the domain

Step 3 reads the *output*, not the request. Any op that moved a length on the way out
— smoothing, clamping, a minimum bar width, an anti-collision nudge — shows up here.
An element that merely declares ``"value": 7`` is a claim; this is evidence.
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field
from typing import Any

from . import operators
from .content import ContentGraph, numbers_in

__all__ = [
    'FigureError', 'Proposal', 'parse_proposal', 'FigureResult',
    'build_figure', 'check_populations', 'FIGURE_CHANNELS', 'FIGURE_RULES',
    'FIGURE_MEASURES', 'measure_from_rule', 'measure_from_unit',
    'COUNT_CLASSIFIERS', 'RATIO_MARKERS', 'DURATION_MARKERS',
    'UNMEASURED', 'check_unmeasured', 'unmeasured_slots', 'parse_reasons',
    'parse_ranges', 'same_population', 'TOLERANCE', 'UNMEASURED_RANGES',
]


class FigureError(Exception):
    """A proposal is incomplete, dishonest, or does not survive reverse measurement."""

    def __init__(self, code: str, message: str, detail: dict | None = None):
        self.code = code
        self.detail = detail or {}
        super().__init__(f'{code}: {message}')


# Which visual channel may carry the value. `area` is deliberately listed and
# deliberately warned about: area grows as the square of a linear size, so an area
# encoding that is not also a length encoding is a factor-of-two lie at 1.41:1. The
# channel is declared here so the figure can be held to *its own* claim.
FIGURE_CHANNELS = {'height', 'length', 'angle', 'area'}

FIGURE_RULES = {'sum', 'count', 'number', 'ratio', 'const'}

# A read that names no measurement. The rule's read list may contain it where the
# source states a direction and no magnitude — D19's 高经验员工 「几乎无提升甚至略降」
# is the case that forced this. It produces a *mark* and no *value*: the mark has to
# be drawn (hiding the group is the p08 defect) and must not be drawn as a measured
# zero (that is inventing a reading). Every check downstream skips it by name.
UNMEASURED = 'unmeasured'

# ...and a mark that skips every check has to say why, on the page. This is the same
# lesson as ``has_scale``'s ``if not units: return True``: an exemption the author
# declares and the checker accepts is not a check. So `unmeasured` is not a flag the
# proposal may set and be done with — the slot has to carry a *reason*, that reason
# has to be printed on the page, and the slot always produces a finding naming it.
# A mark may carry no quantity; it may not carry no explanation.
UNMEASURED_REASONS = 'unmeasuredReasons'

# Round 9: a reason is not enough, because a *position* is always a value. Round 8
# answered "where do you put a mark with no reading" by lifting it clear of the ruler,
# and that satisfied the letter of "not on the axis" while breaking the page: a point
# above the band reads as the largest number on it. The height channel has no slot for
# "no value" — every y is some number — so the *form* has to change, not the offset.
#
# An unmeasured slot therefore declares the **interval it could occupy** instead of a
# position: ``unmeasuredRanges: {"2": [-2, 2]}``. Two obligations follow, and the
# second is what makes the first mean anything:
#
#   1. the declaration exists, lo < hi, and both ends are inside the domain;
#   2. the emitted geometry spans exactly [lo, hi] — the top edge inverts to hi, the
#      bottom edge to lo, within the same 0.5% tolerance every other mark is held to.
#
# `lo == hi` is refused as a point wearing an interval's clothes: it is the zero moved
# into the domain rather than a statement of ignorance.
UNMEASURED_RANGES = 'unmeasuredRanges'

# **A zero-length mark has to say what it means, and the label is not the mechanism.**
#
# R14 changed a zero bar from `max(length, 1.0)` to `max(length, 0.0)`, and the reason was
# right: a 1pt bar beside a 152pt bar reads as "a little bit of something", and the one
# segment whose length is not an opinion is the zero. What R14 left behind is the *other*
# half: a zero-width mark is a drawn object that means nothing on its own. It could be "the
# quantity was measured and it is zero" or "this reading does not exist yet" — the same
# 8-point gap, two opposite claims.
#
# R14 answered that with a caption (`I 状态允许 0 项操作`) and asked the Director whether a
# caption is enough. Ruling 4 says: label-carried semantics approved for now, but add a
# declaration, because a displayed zero is a semantic object and an undocumented convention
# is not a contract. So a slot whose value is 0 must carry `markAbsent` — a word from a
# closed vocabulary, not free text — and the audit refuses a zero-width mark without one.
#
# The vocabulary is closed because "absent" has exactly four meanings in data work, and a
# fifth would be a sentence pretending to be a state:
#
#   * ``no-data``     — nothing was measured here; the zero is a placeholder for silence;
#   * ``not-yet``     — the thing did not exist in this period, so the value is genuinely 0
#                       and the 0 is an event (the first year a benchmark was published);
#   * ``measured-zero`` — measured, and the answer is zero. The bar's absence *is* the
#                       finding.
#   * ``not-applicable`` — the row is not a question for this subject at all. **R16 §2
#                       ruling 4 added it**, and the reason is a distinction the first
#                       three could not make: `no-data` says "we looked and found
#                       nothing", `not-applicable` says "this category was never a
#                       candidate here". A table that lists three provinces and one of
#                       them has no such office must not print a zero that a reader could
#                       read as "the office measured zero".
#
# **Why not just require a label.** Because a label is prose and prose is not a state: the
# `markAbsent` declaration is what the audit reads, and the label is what the reader reads.
# The two must agree, so ``check_absent`` also asks whether the slot's own label is
# present — a declaration with no label is a state nobody is told about.
MARK_ABSENT = 'markAbsent'

MARK_ABSENT_STATES = ('no-data', 'not-yet', 'measured-zero', 'not-applicable')

# States that assert the quantity *is* zero, as opposed to abstaining. A `not-yet` or a
# `measured-zero` may be read off the axis at 0 by a reader, which is why they still have
# to print a label; `no-data` says the axis position is not a reading at all, and
# `not-applicable` says the axis does not apply to this row.

# States that abstain — the reader must not read a value off the axis at all. Kept as its
# own tuple because the label obligation differs: a `measured-zero`'s label states the
# reading, an abstaining state's label states the *reason* there is no reading. Both are
# labels, so both are required; what changes is what the label has to say, and that is
# checked in `check_absent`'s message rather than by a vocabulary test.

# How many positional reads on *one page* turn into a single charge (R18 §2 ruling 3).
#
# A positional read is one authoring decision — `number(text,0)` instead of `number(text,'芬尼')`
# — and a page that made it five times has not made five different mistakes. R17 promoted the
# diagnostic to `info` and the seven decks then carried **53 of them**: the sixth subject alone
# had twelve, four of them on p03. Fifty-three identical rows do not tell a reviewer which page
# to fix; they bury the twelve that do.
#
# So the ruling's number: at five on one page, the page is charged **once, as a minor** — the
# severity moves because repetition is the thing being priced, and one page's habit is a
# defect rather than a warning. Below five, the individual `info` rows stay: two positional
# reads on two marks is a warning about form, and a warning that costs a point is a warning
# nobody can afford to keep.
#
# The individual rows are *kept and tagged* rather than deleted. A merged count that also
# deletes its evidence is a metric an indifferent implementation can satisfy — the reviewer
# would see "1 minor" and have no way to check what it stands for. `merged: true` on each row
# says which findings the charge accounts for.
POSITIONAL_MERGE_AT = 5

# **The key the notation owes the reader (R18 §2 ruling 5).**
#
# The four marks are shapes: ● filled dot, ○ hollow dot, ⌀ slashed ring, — short dash. A
# reader who has not been told what they mean has been shown four symbols, not a fact —
# and the two abstaining states are exactly the ones a reader will guess wrong, because
# "a dot at zero" and "a dash at zero" both look like "nothing" until someone says which
# nothing. The Director's ruling makes the key an obligation rather than a courtesy: a page
# that *draws* a mark from this vocabulary must also *print* the vocabulary.
#
# The words live here, next to the states, so the criterion that enforces the key and the
# renderer that draws it read one table. A second copy of these four strings in the audit
# would be a second answer to "what does ⌀ mean", and the two would drift the first time
# a word was reworded.
MARK_ABSENT_WORDS = {
    'measured-zero': ('●', '测得为零'),
    'not-yet': ('○', '尚无数据'),
    'no-data': ('⌀', '查无记录'),
    'not-applicable': ('—', '不适用'),
}

# How many of a page's four state words must appear on the page for its key to count.
# **All four, not the one or two the page uses.** A key that explains only the marks a page
# happens to draw is not a key: the reader meets ● on p04 and — on p09, and a page-local
# key means the notation has to be re-learned on every page that uses it. Four words is
# under forty characters on one line, which is the whole argument for doing it once.
MARK_ABSENT_KEY_STATES = MARK_ABSENT_STATES

# What the mark's *quantity* is, as opposed to where it came from. A rule says "sum
# the weights"; a measure says "weight is the dimension". They are different facts,
# and the round-6 defect was that only the first one was written down: p05 summed
# weights and labelled the axis 条证据, so the axis counted something the geometry had
# never counted. Four dimensions, closed set, no free text — a dimension that can be
# typed is a dimension nobody can check.
FIGURE_MEASURES = {'weight', 'count', 'ratio', 'duration'}

# Classifiers that assert "this many things". A weight of 4 is a degree on a 1–5
# scale; 4 条证据 is four items, and those are not the same quantity. The list is
# about the *word*, not about any element's name.
COUNT_CLASSIFIERS = ('条', '个', '次', '位', '家', '篇', '人', '名', '项')
RATIO_MARKERS = ('%', 'pp', '倍', '百分点')
DURATION_MARKERS = ('年', '月', '天', '小时')


def number_spans(text: str) -> list[tuple[str, int, int, str]]:
    """Every number in a sentence, with its span and the noun phrase that names it.

    ``numbers_in`` answers "what numbers are in this sentence". This answers the
    question that decides whether a *read* is correct: **what is each number a
    number of.**

    The naming rule is the one Chinese and English share in this deck's writing:
    the quantity is named *after* the figure. ``5400 亿参数`` — 5400 is a count of
    亿参数. ``MMLU 60%`` — 60 is a percentage of MMLU. A year is a year because a
    calendar word follows it. So the name is taken from the text immediately after
    the number, up to the next punctuation or the next number, and the classifier
    word that ends that run (参数 / 倍 / % / 天 / 个) is what the name is *about*.

    **Only the tail, and the first blind deck is why.** 「2015 年客运量 138 亿人次」
    has two numbers and two units; reading the words on *both* sides of a number made
    138's context contain 「年」 from the date at the head of the clause, so a count on
    a year-by-year sentence classified as a duration. A number's unit is the phrase
    after it; the phrase before it belongs to the sentence.
    """
    text = str(text or '')
    out: list[tuple[str, int, int, str]] = []
    for index, match in enumerate(_NUMBER_WITH_UNIT().finditer(text)):
        token = match.group(0)
        end = match.end()
        tail = text[end:end + 12]
        # stop the tail at the next number or at a hard punctuation
        stop = len(tail)
        for mark in ('，', ',', '；', ';', '。', '.', '、', '\n'):
            here = tail.find(mark)
            if 0 <= here < stop:
                stop = here
        tail = tail[:stop]
        out.append((token, index, match.start(), tail.strip()))
    return out


def diagnose_number_reads(sentence: str, read, context: str = '',
                          measure: str = '', unit: str = '') -> list[dict]:
    """Whether a `number(text,...)` read can be trusted, and if not, why.

    **T1 of round 14, and the honest scale's real hole.** `number(text,[1,3])` means
    "the second and fourth numbers in this sentence". R13 shipped that on p06b and it
    read **60 and 2024** — the MMLU threshold and a year — onto a 0–5400 parameter
    axis. Nothing reported it, because both values are *inside* the domain:
    `figure-mark-offscale` only fires when a mark leaves the plot, so a wrong number
    in the right range is invisible to every gate the engine had.

    Two diagnoses, and they are deliberately different:

    ``figure-number-drift``  A positional read whose targets are *not* the same kind
                             of quantity as the axis claims. Checked against the
                             proposal's `measure` and the axis `unit`: a read that
                             lands on a calendar year on an axis measured in 亿参数
                             is drifting, whichever position it came from. This is a
                             `blocker` — the mark draws a false number.

    ``figure-number-positional``  Any positional read at all, even one that happens to
                             be right today. A position is not a name: insert a clause
                             and every mark moves. This is an `info` — it is a warning
                             about the *form*, not a claim about today's values, and
                             wiring it to a severity would punish a page that is
                             currently correct.

    Both are diagnostics, not audit codes: the Director's T1 says "不加 audit 码" and
    leaves the promotion question to R17. They are returned for the propose layer to
    print, and `_codes.py` does not count them because they carry ``diagnostic`` as
    their key rather than ``code``.

    ``read`` is an int, a ``(a, b)`` tuple, a list of either, or a name string. A name
    is only checked for *existence* in the sentence: a named read that the sentence
    does not support is an error the reader must see.
    """
    sentence = str(sentence or '')
    spans = number_spans(sentence)
    tokens = [item[0] for item in spans]
    if isinstance(read, str):
        name = read.strip()
        # **`unmeasured` is a sentinel, not a quantity name.** It appears inside a read
        # list (`number(text,[3,2,unmeasured])`) to mark a slot that carries no reading,
        # and promoting this diagnostic to an audit code is what first made the mix-up
        # matter: read as a name it produced 「这个量名没有出现在句子里」 on a page whose
        # third mark is deliberately undeclared, which is a blocker invented out of a
        # word the engine itself told the author to write. The sentinel is the engine's
        # vocabulary; a name is the sentence's.
        if not name or name in ('text', UNMEASURED):
            return []
        if name not in sentence:
            return [{
                'diagnostic': 'figure-number-named-missing',
                'severity': 'blocker',
                'message': (f'number(text,{name!r}) 按量名取数，但这个量名没有出现在句子里：'
                            f'「{sentence[:40]}」。量名必须逐字出现在节点原文里；'
                            f'若原文用的是别的说法，把 rule 改成那个说法，或改用位置索引并'
                            f'接受它会随句子增删漂移。'),
                'evidence': {'context': context, 'name': name,
                             'sentence': sentence[:120], 'numbers': tokens},
            }]
        # A named read is still checked for *kind*: the name must sit on a number.
        return []

    out: list[dict] = []
    reads = read if isinstance(read, list) else [read]
    for position, item in enumerate(reads):
        if isinstance(item, tuple):
            indices = [int(item[0]), int(item[1])]
        elif isinstance(item, int):
            indices = [item]
        else:
            continue
        landed = [spans[index] for index in indices if 0 <= index < len(spans)]
        if not landed:
            continue
        # **The drift test: did any target land on a quantity of another kind?**
        #
        # A year is the clearest case and the one that shipped: D3 states `2022` and
        # `2024` beside its parameter counts, so `[1,3]` took a year and a threshold
        # onto an axis measured in 亿参数. The test is not "is it a year" but "does the
        # name that follows it agree with the axis's own unit" — a number whose local
        # context carries a *different* unit from the axis is a number about something
        # else, whatever position it sat at.
        drift = [span for span in landed if _names_other_unit(span, measure, unit)]
        if drift:
            out.append({
                'diagnostic': 'figure-number-drift',
                'severity': 'blocker',
                'message': (f'number(text,{item}) 在这个节点上取到的是别的量：'
                            f'{("、".join(f"{span[0]}（{span[3]}）" for span in drift))}，'
                            f'而这条轴的量是「{measure or "未声明"}」'
                            f'{f"、单位「{unit}」" if unit else ""}。'
                            f'域内的错值不会被 figure-mark-offscale 抓到 —— '
                            f'轴是对的，标记位置也在轴内，只是被标上了别的量。'
                            f"改用按量名取数：number(text,'{unit or measure or '量名'}')，"
                            f'或把索引改到真正承载该量的那个数字。'),
                'evidence': {'context': context, 'read': item, 'measure': measure,
                             'unit': unit,
                             'drift': [span[0] for span in drift],
                             'names': [span[3] for span in drift],
                             'numbers': tokens, 'sentence': sentence[:140]},
            })
        out.append({
            'diagnostic': 'figure-number-positional',
            'severity': 'info',
            'message': (f'number(text,{item}) 按位置取第 '
                        f'{"、".join(str(i + 1) for i in indices)} 个数字 —— '
                        f'位置不是量名，句子增删一个数就会漂移到别的量上'
                        f'（{context or "?"}）。改用按量名取数：'
                        f"number(text,'{unit or measure or '参数规模'}')，量名取节点原文里的说法。"
                        f'本轮取到的值是 {tokens}。'),
            'evidence': {'context': context, 'read': item,
                         'values': [span[0] for span in landed],
                         'numbers': tokens,
                         'sentence': sentence[:120]},
        })
    return out


# Units that mean the same kind of quantity. A read lands on another kind when the
# words around it name a unit from a *different* class than the axis declares — that is
# what makes `[1,3]` on p06b wrong rather than merely different.
_UNIT_CLASSES = {
    'ratio': ('%', 'pp', '倍', '百分点'),
    'duration': ('天', '日', '小时', '年'),
    'count': ('个', '条', '位', '家', '项', '篇', '人', '名', '次', '起'),
    # **`亿` alone is not a class, and treating it as one made three decks lie.**
    #
    # The bare magnitude character `亿` used to sit in `weight` beside `参数`, on the
    # reasoning that a parameter count is written 「5400 亿参数」. It is also how this
    # deck writes cubic metres, kilowatt-hours and yuan — `2.1 亿立方米水`,
    # `0.4 亿千瓦时电`, `1.1 亿元` — so every one of those classified as a *weight* and
    # `number(text,[0,1])` on the seasonal deck's experiment figure was reported as
    # reading "a quantity of another kind" onto an axis it actually belonged to.
    #
    # A magnitude is a multiplier, not a dimension: `亿` says how much of something,
    # never what. The words that do name the dimension stay — `参数` for weights, and
    # the classifier set for counts — and a unit that names nothing now returns no
    # class at all, which is the honest answer and the one the drift test is written
    # to respect (`not own or not axis` → no drift claim, rather than a guess).
    'weight': ('参数', '亿参数', '参数规模'),
}


def _unit_class(text: str) -> str:
    """Which kind of quantity this text names, by the **nearest** marker to its head.

    The nearest, not the first class that matches anywhere — and that distinction is
    R17's fourth finding against this diagnosis. It used to return the first class in
    dict order whose marker appeared anywhere in the string, so on the sixth subject's
    rank sentence

        「帮工可以收取工钱的方式数为 1 条：他按日计酬、可以受雇…」

    the tail after `1` contains both `条` (a count, 3 characters in) and `日` (inside
    「按日计酬」, a duration, 12 characters in), and `duration` sits above `count` in the
    dict — so a count on a count axis was reported as *drift*, a blocker, on a page whose
    sentence agreed with its own axis.

    A unit is the word attached to the number. In this deck's prose that word comes
    immediately after the digit, before any clause: `1 条`, `7 年`, `2.1 亿立方米`,
    `60%`. So the marker with the smallest offset wins, and a tie between two markers of
    different classes is resolved in favour of the earlier one — which is the same rule,
    applied consistently.

    What this cannot fix, and does not try to: a tail that names two quantities at the
    same distance. That is a sentence defect, and the message the drift check prints
    quotes both the tail and the axis so the author can rewrite it.
    """
    haystack = str(text or '')
    if not haystack:
        return ''
    # **Longest marker first, then nearest.** Two rules, and both are needed.
    #
    # R17 found this in three passes, and each pass exposed one more layer:
    #
    #   1. the original picked the first *class* with a match anywhere, so 「1 条：他按日
    #      计酬」 was a duration because 日 sat above 条 in the dict;
    #   2. nearest-offset alone then read 「18.8 个百分点」 as a **count**, because 个
    #      starts at offset 0 and 百分点 at offset 1 — the shorter word is the prefix of
    #      the longer one, so "nearest" prefers the fragment;
    #   3. so the scan is ordered by marker length, and only among markers of equal
    #      length does the nearest one win.
    #
    # A longer marker is always the more specific word, and no unit in this vocabulary is
    # a suffix of another with a different meaning. Longest-then-nearest reads the way a
    # person does: 个百分点 is one word, not 个 plus 百分点.
    best: tuple[int, int, str] | None = None
    for name, markers in _UNIT_CLASSES.items():
        for marker in markers:
            at = haystack.find(marker)
            if at < 0:
                continue
            key = (-len(marker), at, name)
            if best is None or key[:2] < best[:2]:
                best = key
    return best[2] if best else ''


def _unit_of(number: str, tail: str) -> str:
    """Which kind of quantity a number is, read from the words that *follow* it.

    Only the tail. A number's unit in this deck's prose is the noun phrase after it —
    `5400 亿参数`, `138 亿人次`, `9.7%` — and the words *before* it belong to the
    sentence, not to the mark: in 「2015 年客运量 138 亿人次」 the `年` belongs to the
    date at the start of the clause, and reading it as 138's unit made every count on
    a year-by-year sentence look like a duration. That false positive was found by the
    first blind deck, not by reasoning — see `_r14_selfcheck` M2h.
    """
    return _unit_class(tail)


def _names_other_unit(span: tuple[str, int, int, str], measure: str, unit: str) -> bool:
    """Whether this number's own context says it is a quantity of a different kind.

    A year is the specific case the round was written for, and it is a *duration*
    word — which is why the axis's own class decides. A page whose axis really is
    years is untouched; a page whose axis is 亿参数 and whose read lands on 2022 is
    reported.
    """
    token, _index, _start, tail = span[0], span[1], span[2], span[3]
    if not str(token).strip():
        return False
    own = _unit_of(token, tail)
    axis = _unit_class(f'{measure} {unit}')
    if not own or not axis:
        return False
    return own != axis


def _NUMBER_WITH_UNIT():
    """The same tokenizer `content.numbers_in` uses, so an index means the same
    position in both modules.

    A second regex with its own opinion about what a number is would let `number(text,3)`
    and `preserve`'s check disagree about the third number in one sentence — and the
    whole class of defect this round is about is two readers of one sentence disagreeing.
    """
    from .content import _NUM_RE
    return _NUM_RE


def measure_from_rule(rule: str, args: dict) -> str:
    """The dimension a rule *must* be producing, or ``''`` when it does not say.

    ``sum(weight)`` sums weights, so its measure is weight whether or not anyone
    wrote it down. ``number(text,n)`` only says *where* the number was read from — a
    benchmark gain and a headcount are both "the third number in the sentence" — so
    it constrains nothing and returns empty rather than guessing.
    """
    if rule == 'sum':
        return 'weight' if str(args.get('of') or 'weight') == 'weight' else ''
    if rule == 'count':
        return 'count'
    if rule == 'ratio':
        return 'ratio'
    return ''


def measure_from_unit(unit: str) -> str:
    """The dimension a unit *claims*, or ``''`` when the unit is uninformative.

    Read in this order: a percentage or a fold is a ratio, a calendar word is a
    duration, a classifier is a count. ``权重`` matches none of them — it names a
    quantity the deck defines for itself, which is why p05's axis says 权重 and the
    standfirst says what a weight *is*.
    """
    text = str(unit or '').strip()
    if not text:
        return ''
    if any(marker in text for marker in RATIO_MARKERS):
        return 'ratio'
    if any(marker in text for marker in DURATION_MARKERS):
        return 'duration'
    if any(marker in text for marker in COUNT_CLASSIFIERS):
        return 'count'
    return ''


@dataclass
class Proposal:
    """The five-tuple, parsed and validated but not yet computed."""
    mark: str
    nodes: list[str]
    channel: str
    rule: str
    population: str
    args: dict[str, Any] = field(default_factory=dict)
    scale: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)
    measure: str = ''
    measureDeclared: str = ''
    measureFromRule: str = ''
    measureFromUnit: str = ''
    multipleReads: bool = False
    unmeasured: set = field(default_factory=set)
    # slot → the sentence that says why this mark has no reading. Declared once, at
    # parse time, so a slot marked `unmeasured` without an entry is refused before any
    # geometry exists — the exemption has to be argued, not defaulted.
    unmeasuredReasons: dict = field(default_factory=dict)
    # slot → (lo, hi): where the unread mark could fall. A slot with no entry is
    # recorded as a problem rather than refused, so the figure still draws and the
    # geometry checks behind it still have something to read (see parse_ranges).
    unmeasuredRanges: dict = field(default_factory=dict)
    rangeProblems: list = field(default_factory=list)
    # slot → {'state': <one of MARK_ABSENT_STATES>}. Read at parse time from
    # `markAbsent`, so a zero-width mark's meaning is a declaration the page makes rather
    # than a convention the renderer picked. Absence of an entry means "the author said
    # nothing", which `check_absent` reports — it is not treated as a default.
    absent: dict = field(default_factory=dict)
    # Every `number(text, …)` read that `diagnose_number_reads` had something to say
    # about (R17 T1 ③). Collected here rather than raised at the read, because a read is
    # checked before the figure has drawn anything and a *finding* needs the page. The
    # three names it can carry — `figure-number-drift`, `figure-number-positional`,
    # `figure-number-named-missing` — are audit codes as of R17; before that they were
    # printed by the propose layer and read by `_r14_selfcheck`, so nothing on a real
    # deck ever depended on them.
    readDiagnostics: list = field(default_factory=list)

    def reason_for(self, slot: int) -> str:
        return str(self.unmeasuredReasons.get(int(slot)) or '').strip()

    def range_for(self, slot: int):
        return self.unmeasuredRanges.get(int(slot))

    def as_dict(self) -> dict:
        return {
            'mark': self.mark, 'nodes': list(self.nodes),
            'channel': self.channel, 'rule': self.rule,
            'population': self.population, 'args': dict(self.args),
            'scale': dict(self.scale), 'measure': self.measure,
            'multipleReads': self.multipleReads,
            'unmeasured': sorted(self.unmeasured),
            'unmeasuredReasons': {str(slot): text
                                  for slot, text in sorted(self.unmeasuredReasons.items())},
            'unmeasuredRanges': {str(slot): list(pair)
                                 for slot, pair in sorted(self.unmeasuredRanges.items())},
            'markAbsent': {str(slot): dict(record)
                           for slot, record in sorted(self.absent.items())},
        }


@dataclass
class FigureResult:
    """What one figure resolved to, including the reverse measurement."""
    proposal: Proposal
    values: list[float]
    scale: dict[str, Any]
    recovered: list[float]
    errors: list[float]
    findings: list[dict] = field(default_factory=list)

    @property
    def worst_error(self) -> float:
        return max(self.errors) if self.errors else 0.0


# ------------------------------------------------------------------ parsing --

def _rule_of(raw: dict, path: str) -> tuple[str, dict]:
    """Read the ``rule`` of a proposal, which may be written as a string or an object.

    Two spellings, one meaning: ``"sum(weight)"`` and
    ``{"kind": "sum", "of": "weight"}`` describe the same computation. The string
    form is what a person writes; the object form is what a generator emits. Both
    are parsed here so neither path can quietly skip validation.
    """
    spec = raw.get('rule')
    if isinstance(spec, dict):
        kind = str(spec.get('kind') or '').strip().lower()
        args = {key: value for key, value in spec.items() if key != 'kind'}
        return kind, args
    text = str(spec or '').strip()
    if not text:
        return '', {}
    head, _, tail = text.partition('(')
    kind = head.strip().lower()
    inner = tail.rstrip(')').strip()
    args: dict[str, Any] = {}
    if kind == 'sum':
        args['of'] = inner or 'weight'
    elif kind == 'count':
        args['of'] = inner or 'nodes'
    elif kind == 'number':
        # `number(text,3)` reads the fourth number in the node's sentence.
        # `number(text,3-1)` reads the *change* between two of them — "71.7 from a
        # 4.4 start" is a movement of 67.3, and that movement is a quantity the
        # sentence asserts. Without the span form, a page ranking three *gains*
        # would have to put a gain beside a level on one axis, which is the p08
        # defect in a different costume.
        #
        # `number(text,[3-1,4,5])` gives one read per mark, which is how three bars
        # come out of one sentence without any of the three numbers being typed.
        #
        # `number(text,'参数规模')` names the quantity instead of counting positions.
        # This is the form R14 adds (T1): a position is not a name, so inserting a
        # clause moves every mark. A quoted argument that is not a position spec is
        # taken as a name and resolved against the sentence's own wording.
        parts = _split_args(inner)
        args['pattern'] = parts[0] if parts and parts[0] else 'text'
        spec = parts[1] if len(parts) > 1 else '0'
        spec = spec.strip()
        if len(spec) >= 2 and spec[0] == spec[-1] and spec[0] in ('"', "'"):
            args['n'] = spec[1:-1]
            args['named'] = True
        elif _looks_named(spec):
            args['n'] = spec
            args['named'] = True
        else:
            args['n'] = _parse_reads(spec)
            args['named'] = False
    elif kind == 'ratio':
        parts = [piece.strip() for piece in inner.split(',')]
        args['a'] = int(parts[0]) if parts and parts[0].lstrip('-').isdigit() else 0
        args['b'] = int(parts[1]) if len(parts) > 1 and parts[1].lstrip('-').isdigit() else 1
    elif kind == 'const':
        args['x'] = inner
    return kind, args


def _looks_named(spec: str) -> bool:
    """Whether an unquoted read argument can only be a *name* rather than a position.

    The position grammar is closed: digits, `+ - .` and brackets. Anything else — 参数规模,
    住院日, 耐药率 — is a word, and a word is what a named read is made of. The test is
    written as "does this parse as a position" rather than "does this look Chinese",
    because the second version would take a typo (`text,3x`) for a name and quietly
    look for a number called "3x".
    """
    text = str(spec or '').strip()
    if not text:
        return False
    # `unmeasured` is a *keyword*, not a name. It reads as a word, and treating it as
    # one would turn R9's "this group has no reading" declaration into a search for a
    # number labelled 「unmeasured」 — every unmeasured slot in the deck would fail with
    # `figure-number-missing`, which is the opposite of what the keyword means.
    if text.lower() == UNMEASURED:
        return False
    # A bracketed spec is a *list of reads*, and `[3,2,unmeasured]` mixes positions
    # with the keyword. The list grammar is closed, so it is never a name.
    if text.startswith('['):
        return False
    return not all(char.isdigit() or char in '[]+-−.,' for char in text)


def _read_number(found: list[str], read, node_id: str, path: str,
                 sentence: str = '') -> float:
    """One read spec against one sentence's numbers.

    ``read`` is an index, an ``(a, b)`` pair, or **a name**.

    The pair is the *change* between two numbers the sentence states — "4.4 → 71.7" is
    a movement of 67.3 — which is what lets a page rank three gains without ranking a
    level beside a gain.

    **The name form is round 14's T1.** ``number(text,'参数规模')`` reads the number
    whose immediate context names that quantity, instead of the number that happens to
    sit at position *n*. A position drifts the moment somebody inserts a clause; a name
    does not. When the name is not found, the error quotes the sentence's numbers *with
    their own names* so the author can see which name to use — a diagnostic that says
    only "not found" sends the author back to guessing positions, which is the failure
    this form exists to end.
    """
    if isinstance(read, str):
        name = read.strip()
        spans = number_spans(sentence)
        hits = [span for span in spans if name and name in span[3]]
        if not hits:
            catalogue = '；'.join(f'{span[0]}（{span[3]}）' for span in spans) or '（没有数字）'
            # **The specific code, not the general one (R17 T1 ③).**
            #
            # `figure-number-missing` is the family's code for "the read could not be
            # performed": too few numbers in the sentence, an index past the end, a
            # pattern that is not there. A *name* that the sentence does not contain is a
            # narrower and more dangerous failure — the author believes they specified
            # which quantity they meant, and did not, so the number came from nowhere.
            #
            # The two were one code until R17 promoted the diagnostics, and the promotion
            # is what exposed it: `diagnose_number_reads` had a `figure-number-named-
            # missing` branch that could never fire through the engine, because
            # `_read_number` raised first. A diagnostic that cannot be reached is not a
            # check, it is a comment — so the raise moves to the specific code.
            raise FigureError(
                'figure-number-named-missing',
                f'{path}.rule: node {node_id} 里没有以「{name}」为量名的数字。'
                f'这句的数字是：{catalogue}。'
                f"把 rule 改成其中一个量名的说法，例如 number(text,'{spans[0][3].split('｜')[0][:8] if spans else '参数规模'}')；"
                f'量名必须逐字出现在节点原文里。',
                {'node': node_id, 'name': name,
                 'numbers': [span[0] for span in spans],
                 'catalogue': catalogue})
        return float(hits[0][0].replace(',', ''))
    if isinstance(read, tuple):
        a, b = int(read[0]), int(read[1])
        if max(a, b) >= len(found):
            raise FigureError(
                'figure-number-missing',
                f'{path}.rule: node {node_id} has {len(found)} numbers, the read '
                f'({a}, {b}) needs numbers {a + 1} and {b + 1}',
                {'node': node_id, 'count': len(found)})
        return abs(float(found[a]) - float(found[b]))
    index = int(read)
    if index >= len(found):
        raise FigureError(
            'figure-number-missing',
            f'{path}.rule: node {node_id} has {len(found)} numbers, '
            f'number(text,{index}) asks for number {index + 1}',
            {'node': node_id, 'count': len(found)})
    return float(found[index])


def parse_proposal(raw: dict, graph: ContentGraph | None, path: str) -> Proposal:
    """Validate the five-tuple. Every missing or dishonest part is its own finding."""
    if not isinstance(raw, dict):
        raise FigureError('figure-encoding-undeclared',
                          f'{path}: a proposal must be an object', {'path': path})
    problems: list[str] = []

    mark = str(raw.get('mark') or '').strip()
    if not mark:
        problems.append('mark')

    nodes_raw = raw.get('nodes')
    nodes = [str(item).strip() for item in nodes_raw] if isinstance(nodes_raw, list) else []
    nodes = [item for item in nodes if item]
    if not nodes:
        problems.append('nodes')
    elif graph is not None:
        missing = [item for item in nodes if graph.node(item) is None]
        if missing:
            raise FigureError(
                'figure-encoding-undeclared',
                f'{path}.nodes: {refs(missing)} not declared in the content graph',
                {'path': f'{path}.nodes', 'missing': missing})

    channel = str(raw.get('channel') or '').strip().lower()
    if not channel:
        problems.append('channel')
    elif channel not in FIGURE_CHANNELS:
        raise FigureError(
            'figure-encoding-undeclared',
            f'{path}.channel: "{channel}" is not one of {sorted(FIGURE_CHANNELS)}',
            {'path': f'{path}.channel', 'channel': channel})

    kind, args = _rule_of(raw, path)
    if not kind:
        problems.append('rule')
    elif kind not in FIGURE_RULES:
        raise FigureError(
            'figure-encoding-undeclared',
            f'{path}.rule: "{kind}" is not one of {sorted(FIGURE_RULES)} — the five '
            'rules are the entire vocabulary of "where a value comes from"',
            {'path': f'{path}.rule', 'rule': kind})

    population = str(raw.get('population') or '').strip()
    if not population:
        problems.append('population')

    if problems:
        raise FigureError(
            'figure-encoding-undeclared',
            f'{path}: a proposal must declare {", ".join(problems)} — a mark whose '
            'meaning is not written down cannot be checked',
            {'path': path, 'missing': problems})

    if kind == 'const':
        raise FigureError(
            'figure-value-typed',
            f'{path}.rule: const({args.get("x")}) cannot encode a quantity — a value '
            'typed into the deck is the defect this check exists to remove. Use '
            'sum(weight), count(nodes), number(text,n) or ratio(a,b).',
            {'path': f'{path}.rule', 'value': args.get('x')})

    scene = raw.get('scale') or {}
    if not isinstance(scene, dict):
        raise FigureError('figure-no-scale',
                          f'{path}.scale: must be an object', {'path': f'{path}.scale'})

    measure = _resolve_measure(raw, kind, args, scene, path)
    # An `unmeasured` slot removes one mark from every downstream comparison, so the
    # reasons are settled here — at parse time, before any geometry exists — rather
    # than being read off the labels afterwards. A proposal that exempts a mark and
    # does not say why never reaches a page.
    slots = unmeasured_slots(args)
    reasons = parse_reasons(raw, slots, path) if slots else {}
    # The interval is settled here too, for the same reason: it is a declaration, and
    # a declaration is checkable before any geometry exists. The domain it must fit
    # inside is the one the proposal itself declared.
    declared = scene.get('domain')
    bounds = declared if isinstance(declared, dict) else {}
    ranges, range_problems = parse_ranges(
        raw, slots, {'min': float(bounds.get('min') or 0.0),
                     'max': bounds.get('max', 'auto')}, path) if slots else ({}, [])
    absent = parse_absent(raw, path)
    # **`multipleReads` was checked but never read, and the self-check is how it was found.**
    #
    # `bind_labels` refuses two labels on one (node, slot) *unless* `proposal.multipleReads`
    # — and that field was declared on the dataclass, reported in `as_dict`, and never set
    # by any parser. So the escape hatch the message advertises (`必须声明 multipleReads`)
    # did not exist: an author who followed the advice added the key and got the same
    # blocker, with no way to tell whether they had spelled it wrong or the engine ignored
    # them. R15's fourth blind deck hit it on the first slope page — one node, two readings
    # (天然 15.8 and 库区 9.4) on one sentence, the exact case the message describes.
    #
    # Three spellings, all meaning the same thing, because a silent no-op is worse than a
    # strict parser: the declared key, the read-list form (`[0,1]` already implies it), and
    # two labels naming different reads of one node.
    reads = (args or {}).get('n')
    declared_multiple = bool(raw.get('multipleReads'))
    implied_multiple = (isinstance(reads, list) and len(set(
        str(item) for item in reads)) > 1
        and len(nodes) == 1)
    multiple = declared_multiple or implied_multiple
    return Proposal(mark=mark, nodes=nodes, channel=channel, rule=kind,
                    population=population, args=args, scale=scene, raw=raw,
                    measure=measure['measure'],
                    measureDeclared=measure['declared'],
                    measureFromRule=measure['fromRule'],
                    measureFromUnit=measure['fromUnit'],
                    unmeasured=set(slots),
                    unmeasuredReasons=reasons,
                    unmeasuredRanges=ranges,
                    rangeProblems=range_problems,
                    absent=absent,
                    multipleReads=multiple)


# The dimensions that mean "a degree on the deck's own importance scale". `score` is
# not a declarable measure (the closed set is four); it is listed here so that a
# future rule that derives it gets the same classifier test rather than silently
# skipping it.
WEIGHT_MEASURES = ('weight', 'score')


def _resolve_measure(raw: dict, rule: str, args: dict, scene: dict,
                     path: str) -> dict:
    """Settle what the mark *measures*, and refuse the three ways it can lie.

    Three sources of truth, and they are deliberately not interchangeable:

    * the declaration (``measure``) — what the author says the dimension is;
    * the rule — ``sum(weight)`` cannot produce anything but a weight;
    * the unit — ``条`` cannot label anything but a count.

    Any two of them disagreeing is a defect, because the axis then states a quantity
    the geometry never computed. p05 was exactly that: ``sum(weight)`` over six
    grouped nodes gave 4/4/5/4/5/7 and the axis called them 条证据 — so the reader was
    told each peak was "that many evidence points", the ticks promised a 3.5, and the
    standfirst said 2025 承载两次 next to a peak of seven. One word, three
    contradictions. The unit is a unit of *something*; this is the check that makes
    the something named.
    """
    declared = str(raw.get('measure') or '').strip().lower()
    if declared and declared not in FIGURE_MEASURES:
        raise FigureError(
            'figure-measure-mismatch',
            f'{path}.measure: "{declared}" is not one of {sorted(FIGURE_MEASURES)} — '
            'the measure is a closed set of dimensions, not a name for one',
            {'path': f'{path}.measure', 'declared': declared,
             'allowed': sorted(FIGURE_MEASURES)})

    from_rule = measure_from_rule(rule, args)
    from_unit = measure_from_unit(scene.get('unit') or '')
    # The declaration wins over the rule only when the rule is silent; otherwise the
    # rule *is* the derivation and a declaration contradicting it is a claim about a
    # computation that did not happen.
    if declared and from_rule and declared != from_rule:
        raise FigureError(
            'figure-measure-mismatch',
            f'{path}.measure: declared "{declared}" but rule {rule} produces '
            f'{from_rule} — {rule} cannot be made to measure {declared}',
            {'path': f'{path}.measure', 'declared': declared,
             'rule': f'{rule}', 'derived': from_rule})
    measure = declared or from_rule or from_unit

    # The unit is the reader-facing half of the same claim. A weight axis labelled in
    # classifiers says "4 条" — four items — for a value that is a degree of
    # importance; a count axis labelled "%" says a share of a population it never
    # measured. Comparing dimensions rather than element names is what lets `权重`,
    # `pp` and `%` all pass without a whitelist.
    if measure and from_unit and measure != from_unit:
        # The weight-versus-classifier case gets its own sentence because it is the
        # one that actually shipped: a 1–5 importance sum labelled 条 gets read as
        # "four items", and a reader who counts the items gets four nodes. The check
        # is the same dimension comparison; only the explanation differs.
        if measure in WEIGHT_MEASURES and from_unit == 'count':
            message = (f'{path}.scale.unit: "{scene.get("unit")}" counts items, but '
                       f'this mark measures {measure} — a degree of importance is not '
                       'a number of things; the axis would invite the reader to count '
                       'and get a different number from the one drawn')
        else:
            message = (f'{path}.scale.unit: "{scene.get("unit")}" names {from_unit}, '
                       f'but this mark measures {measure} — the axis would state a '
                       'quantity the geometry never computed')
        raise FigureError(
            'figure-unit-mismatch', message,
            {'path': f'{path}.scale.unit', 'unit': scene.get('unit'),
             'measure': measure, 'unitMeasure': from_unit,
             'rule': rule, 'declared': declared})
    return {'measure': measure, 'declared': declared,
            'fromRule': from_rule, 'fromUnit': from_unit}


def _split_args(inner: str) -> list[str]:
    """Split a rule's argument list on top-level commas only.

    ``number(text,[3-1,4,5])`` has commas inside the bracket and one between the
    text argument and the read list. Splitting on every comma turns the list into
    three arguments and the rule silently reads the wrong number — so bracket depth
    is tracked.
    """
    out: list[str] = []
    depth = 0
    current = ''
    for char in str(inner or ''):
        if char in '[(':
            depth += 1
        elif char in '])':
            depth -= 1
        if char == ',' and depth == 0:
            out.append(current.strip())
            current = ''
            continue
        current += char
    if current.strip():
        out.append(current.strip())
    return out


def _parse_reads(spec: str):
    """``"3"`` → 3; ``"3-1"`` → (3, 1); ``"[3-1,4,5]"`` → [(3,1), 4, 5];
    ``"[3,2,unmeasured]"`` → [3, 2, UNMEASURED].

    One grammar for "which number of this sentence", whether the figure has one mark
    or six. A list gives one read per mark; a bare read applies to every mark, which
    is what a single bar means. ``unmeasured`` is the third kind of read: a mark that
    stands for a group the sentence does not quantify.
    """
    text = str(spec or '').strip()
    if text.startswith('[') and text.endswith(']'):
        return [_parse_reads(piece) for piece in text[1:-1].split(',') if piece.strip()]
    if text.lower() == UNMEASURED:
        return UNMEASURED
    if '-' in text[1:]:
        head, _, tail = text.partition('-')
        return (int(head) if head.strip().isdigit() else 0,
                int(tail) if tail.strip().isdigit() else 1)
    return int(text) if text.isdigit() else 0


def unmeasured_slots(args: dict) -> list[int]:
    """The slots a rule's read list marks as having no reading.

    Reading it from ``args['n']`` rather than from the rendered layers is what lets
    the *declaration* be checked before anything is drawn: a slot marked unmeasured is
    an exemption, and an exemption has to be argued at parse time.
    """
    reads = (args or {}).get('n')
    if isinstance(reads, list):
        return [index for index, read in enumerate(reads) if read is UNMEASURED]
    return []


def parse_reasons(raw: dict, slots: list[int], path: str) -> dict[int, str]:
    """Read the reason attached to each unmeasured slot, refusing silence.

    Two spellings, both meaning "slot → why": a mapping keyed by slot index, and a
    list in unmeasured order. A slot with no entry is refused here — ``unmeasured``
    is the one declaration that removes a mark from every check, so letting it stand
    without a reason would be the ``if not units: return True`` defect again, one
    round later and one layer down.
    """
    declared = raw.get(UNMEASURED_REASONS)
    if declared is None:
        declared = raw.get('unmeasuredReason')
    table: dict[int, str] = {}
    if isinstance(declared, dict):
        for key, value in declared.items():
            try:
                table[int(key)] = str(value or '').strip()
            except (TypeError, ValueError):
                continue
    elif isinstance(declared, list):
        for position, slot in enumerate(slots):
            if position < len(declared):
                table[int(slot)] = str(declared[position] or '').strip()
    elif isinstance(declared, str) and len(slots) == 1:
        table[int(slots[0])] = declared.strip()

    missing = [slot for slot in slots if not str(table.get(slot) or '').strip()]
    if missing:
        raise FigureError(
            'figure-unmeasured-unreasoned',
            f'{path}: 第 {", ".join(str(slot + 1) for slot in missing)} 个标记声明为 '
            'unmeasured，却没有给理由 —— 一根不参与任何判据的标记，必须在 proposal 里'
            '写下它为什么没有读数（"unmeasuredReasons": {"2": "原文只说…"}），'
            '并且这句话要印在页面上',
            {'path': path, 'slots': missing,
             'declared': sorted(table)})
    return table


def parse_ranges(raw: dict, slots: list[int], domain: dict, path: str) -> tuple[dict, list]:
    """Read the interval each unmeasured slot could occupy — and record, do not raise.

    The declaration is ``unmeasuredRanges: {"2": [lo, hi]}``. Four ways to get it
    wrong, and each is a different claim:

    * **absent** — the slot would have to be drawn *somewhere*, and in the height
      channel any position is a value;
    * **inverted** — ``[2, -2]`` — the reader cannot tell which end is which;
    * **degenerate** — ``lo == hi`` is a point, and a point on a value axis is the
      measured zero this device exists to avoid;
    * **outside the domain** — an interval that leaves the ruler cannot be drawn
      inside it without silently narrowing the declared uncertainty.

    **Why this returns problems instead of raising.** Round 8 learned this the hard
    way: its two new criteria masked each other on the old p08, because the
    unmeasured-reason check fired at parse time and the figure therefore emitted no
    layers for the column check to read. A declaration check that kills the geometry
    also kills every geometry check behind it — including the one that would have
    caught the p08 defect this round exists for (an unread mark drawn 19.5pt above the
    band, inverting to 45.2). So the omission is recorded, the figure still draws, and
    the finding is raised where the layers exist. Whether the *drawing* is legal is a
    separate question, asked by ``figure-mark-offscale``.
    """
    declared = raw.get(UNMEASURED_RANGES)
    table: dict[int, tuple[float, float]] = {}
    problems: list[dict] = []
    if isinstance(declared, dict):
        for key, value in declared.items():
            try:
                slot = int(key)
            except (TypeError, ValueError):
                continue
            try:
                lo, hi = float(value[0]), float(value[1])
            except (TypeError, ValueError, IndexError):
                problems.append({'slot': slot, 'kind': 'unreadable',
                                 'range': value})
                continue
            table[slot] = (lo, hi)
    elif isinstance(declared, list) and len(declared) == len(slots):
        for slot, value in zip(slots, declared):
            try:
                lo, hi = float(value[0]), float(value[1])
            except (TypeError, ValueError, IndexError):
                problems.append({'slot': slot, 'kind': 'unreadable',
                                 'range': value})
                continue
            table[slot] = (lo, hi)

    low = float(domain.get('min') or 0.0)
    raw_max = domain.get('max')
    high = None if isinstance(raw_max, str) else float(raw_max)

    for slot in slots:
        if slot not in table:
            problems.append({'slot': slot, 'kind': 'missing', 'range': None})
            continue
        lo, hi = table[slot]
        if lo > hi:
            problems.append({'slot': slot, 'kind': 'inverted', 'range': [lo, hi]})
        elif abs(hi - lo) < 1e-9:
            problems.append({'slot': slot, 'kind': 'degenerate', 'range': [lo, hi]})
        elif lo < low - 1e-9 or (high is not None and hi > high + 1e-9):
            problems.append({'slot': slot, 'kind': 'outside', 'range': [lo, hi],
                             'domain': [low, high]})
    return table, problems


def refs(items) -> str:
    """Spell a short id list the way a person reads it, for a report message."""
    items = list(items)
    if len(items) == 1:
        return items[0]
    return '、'.join(items[:-1]) + f' 和 {items[-1]}'


# ----------------------------------------------------------------- labelling --
# A label is bound to a *node*, never to a slot. The difference cost a shipped
# defect: p06 listed three labels in a parallel array against three marks, the
# numbers were right, and two of them stood in front of the wrong bar. Nothing in
# the engine could see it, because "label 2 goes with mark 2" is an assumption the
# layout makes rather than a claim the page states.
#
# So a label says which node it is about (`{"node": "D3", "text": "GPQA"}`), the
# renderer derives the slot from that, and four checks hold the claim to the page:
# the node must exist in the proposal, no node may be labelled twice unless the
# figure reads one sentence several ways (`multipleReads`), the text must be
# traceable to that node's own sentence, and the label's nearest mark must be the
# mark at that node's slot. The last one is the p06 defect, stated geometrically.

# Below this the label is not "the same word" — it is a coincidence of two glyphs.
_LABEL_MIN_TOKEN = 2


def _norm(text: str) -> str:
    """Fold a label or a sentence to comparable form: case, width, separators, space.

    Full-width punctuation and the CJK space are dropped rather than compared, so
    "SWE-BENCH · 真实代码修复" and "SWE-bench 可解编程题…" can be matched on the
    identifier that actually appears in both.
    """
    out = []
    for char in str(text or '').lower():
        if char.isspace():
            continue
        if char in '·・-—–_/|,，.。、:：;；()（）[]【】"\'\"“”‘’+＋':
            continue
        out.append(char)
    return ''.join(out)


def _tokens(text: str) -> list[str]:
    """The separable pieces of a label: split where a label stops naming one thing.

    A label is often two claims joined by a separator — "SWE-BENCH · 真实代码修复"
    names a benchmark and a subject. Matching the whole string would demand that
    the sentence use the *compound*, which no sentence does. Matching a token asks
    the question actually worth asking: does this node's text know this thing?
    """
    pieces: list[str] = []
    current = ''
    for char in str(text or ''):
        if char.isspace() or char in '·・-—–_/|,，.。、:：;；()（）[]【】"\'\"“”‘’+＋与和':
            if current:
                pieces.append(current)
            current = ''
            continue
        current += char
    if current:
        pieces.append(current)
    return [piece.lower() for piece in pieces if piece.strip()]


def _label_traceable(text: str, node_text: str) -> bool:
    """Is this label's wording answerable to that node's own sentence?

    Two legal relations, and no third:

    * a token of the label appears in the node's text — the label names something
      the sentence names (``GPQA``, ``Transformer``, ``评审``);
    * the label states a number the sentence carries — either one it says outright
      or the difference between two of them, because a page ranking *gains* states
      67.3 and the sentence only ever says 4.4 and 71.7.

    The two-character floor stops "提升" from clearing the bar against any sentence
    that happens to say 提升; below it, a hit says nothing about *this* node. And
    the comparison is against content: a topic list would be a whitelist, and a
    whitelist is exactly what a mis-bound label sails through by saying the right
    word in front of the wrong mark.
    """
    want = _norm(text)
    if not want:
        return False
    have = _norm(node_text)
    for token in _tokens(text):
        folded = _norm(token)
        if len(folded) >= _LABEL_MIN_TOKEN and folded in have:
            return True
    # A number is answerable to the sentence's arithmetic, not to its wording: the
    # comparison is by value with a tolerance, because 71.7 − 4.4 is 67.299999…
    # in binary and "close enough" is the only honest way to compare it.
    values = [float(token) for token in numbers_in(node_text)]
    for token in numbers_in(text) + _tokens(text):
        try:
            mine = abs(float(str(token).strip('+%')))
        except ValueError:
            continue
        for value in values:
            if abs(value - mine) < 1e-6:
                return True
        for first in values:
            for second in values:
                if abs(abs(first - second) - mine) < 1e-6:
                    return True
    return False


def _record_text(item: dict) -> str:
    """Every word a label carries, as one string.

    A ridge label is a year card plus an event name plus a caption; a bar label is a
    name plus a caption. The binding question is about the *block of type that sits
    at this mark*, so the whole record answers it — a caption quoting the node's own
    sentence is the strongest possible evidence that the label belongs there.
    """
    parts = []
    for key in ('text', 'label', 'card', 'event', 'body', 'caption'):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value)
    return ' '.join(parts)


def bind_labels(labels, proposal: 'Proposal', graph, path: str) -> tuple[list[dict], list[dict]]:
    """Attach each label to its node's slot, or refuse the page.

    Returns the bound labels (each carrying ``node``, ``slot`` and its own fields)
    and the findings the binding produced. A label that names no node is a blocker
    rather than a fallback: the old positional form is what this round exists to
    delete, so a page still using it has to be migrated, not tolerated.
    """
    findings: list[dict] = []
    if not labels:
        return [], findings
    slots: dict[str, int] = {}
    groups = proposal.raw.get('group')
    grouped = isinstance(groups, list) and bool(groups)
    # **`group` is the normal case, and only one *shape* of it needs read-indexed labels.**
    #
    # Most grouped figures put one node in each group (`[["H1"], ["H2"], ["H3"], ["H4"]]`),
    # so the node alone still names the mark and `labels[].read` is meaningless there. A
    # figure that puts the *same* node in several groups (`[["Q2"], ["Q2"]]`) is the case
    # where the node cannot name the mark — and the first version of this change treated
    # every grouped figure as that case, so the fixture's ridge lost its four year cards
    # (`slot = read` with `read=None` → 0, four records collapsed onto slot 0, and the
    # body text of each card was replaced by `{}`). Seven `a text element needs "text"`
    # failures, from a fix aimed at a different page.
    #
    # So the test is on the *membership*, not on the presence of `group`.
    members = [str(member) for group in (groups or [])
               if isinstance(group, list) for member in group]
    repeated = len(members) != len(set(members))
    if grouped:
        for index, group in enumerate(groups):
            for member in (group if isinstance(group, list) else []):
                slots.setdefault(str(member), index)
    else:
        for index, node_id in enumerate(proposal.nodes):
            slots.setdefault(str(node_id), index)

    reads = proposal.args.get('n')
    multiple = isinstance(reads, list) or repeated
    bound: list[dict] = []
    taken: dict[tuple, int] = {}
    for index, item in enumerate(labels):
        if not isinstance(item, dict):
            findings.append({
                'code': 'figure-label-misbound', 'severity': 'blocker',
                'path': f'{path}.labels[{index}]',
                'message': (f'{path}.labels[{index}] 是字符串；标签必须写成 '
                            '{"node": "D3", "text": "…"} 绑到节点上'),
            })
            continue
        record = dict(item)
        node_id = str(record.get('node') or '').strip()
        if not node_id:
            findings.append({
                'code': 'figure-label-misbound', 'severity': 'blocker',
                'path': f'{path}.labels[{index}]',
                'message': (f'{path}.labels[{index}] 没有 node：按下标绑定会在增删'
                            '标记时静默错位，这正是要消灭的失败模式'),
            })
            continue
        if node_id not in slots:
            findings.append({
                'code': 'figure-label-misbound', 'severity': 'blocker',
                'path': f'{path}.labels[{index}]', 'node': node_id,
                'message': (f'{path}.labels[{index}].node: "{node_id}" 不在本次编译的 '
                            f'{refs(proposal.nodes)} 中'),
            })
            continue
        # A multi-read figure draws several marks from one sentence, so the node
        # alone cannot say which mark a label belongs to. The label declares the
        # read; the read is what distinguishes it, and the value it produced is what
        # the label has to be about.
        slot = slots[node_id]
        read = record.get('read')
        # **Which vocabulary bounds `read` depends on how the marks were produced.**
        #
        # A multi-read rule (`number(text,[0,1])`) has as many reads as its list is long.
        # A grouped figure (`group: [["Q2"], ["Q2"]]`) has as many marks as it has groups,
        # and `labels[].read` there names the *group*, not a read of one sentence. The
        # first version applied the rule's length to both — so a grouped page with two
        # groups and no read list was told its `read: 1` was "超出本条 rule 的 0 个读法",
        # which is true of a rule it is not using.
        span = len(reads) if isinstance(reads, list) else (len(groups) if grouped else 0)
        if multiple:
            if read is None:
                findings.append({
                    'code': 'figure-label-misbound', 'severity': 'blocker',
                    'path': f'{path}.labels[{index}]', 'node': node_id,
                    'message': (f'{path}.labels[{index}]: 这条图从同一个节点产出 '
                                f'{span} 根标记，标签必须声明 read（第几个位置），'
                                '否则它属于哪根标记只能靠下标猜'),
                })
                continue
            try:
                read = int(read)
            except (TypeError, ValueError):
                read = -1
            if not 0 <= read < span:
                findings.append({
                    'code': 'figure-label-misbound', 'severity': 'blocker',
                    'path': f'{path}.labels[{index}]', 'node': node_id, 'read': read,
                    'message': (f'{path}.labels[{index}].read: {read} 超出本条图的 '
                                f'{span} 个位置（0–{span - 1}）'),
                })
                continue
            slot = read
        key = (node_id, slot)
        if key in taken and not (proposal.multipleReads or grouped):
            findings.append({
                'code': 'figure-label-misbound', 'severity': 'blocker',
                'path': f'{path}.labels[{index}]', 'node': node_id, 'slot': slot,
                'message': (f'{path}.labels[{index}]: 节点 "{node_id}" 的第 {slot + 1} '
                            f'根已被第 {taken[key] + 1} 个标签占用；同一节点同一根要标'
                            '两次必须声明 multipleReads，或把这个节点拆成 group 的两组'
                            '（那样 read 就是组号）'),
            })
            continue
        taken.setdefault(key, index)
        text = _record_text(record)
        node = graph.node(node_id) if graph is not None else None
        if node is not None and text and not _label_traceable(text, node.text):
            findings.append({
                'code': 'figure-label-misbound', 'severity': 'blocker',
                'path': f'{path}.labels[{index}]', 'node': node_id,
                'text': text[:60],
                'message': (f'{path}.labels[{index}]: 标签「{text[:28]}」在该节点的文字'
                            f'里找不到依据 —— 既不是原文的片段，也不是原文里的数字：'
                            f'「{node.text[:40]}…」'),
            })
            continue
        record['node'] = node_id
        record['slot'] = slot
        record['read'] = read if multiple else None
        bound.append(record)
    return bound, findings


def check_label_values(bound: list[dict], values: list[float], path: str,
                       unmeasured=()) -> list[dict]:
    """A multi-read label has to state the number its own read produced.

    This is the p06 defect closed at its root. Three bars came from one sentence;
    two of them carried the right lengths and the wrong benchmark. Every value check
    passed, because every value was correct — the *pairing* was wrong, and nothing
    said what each label was supposed to be about. When a read is declared, the
    number that read produced is the one distinguishing fact, so the label has to
    contain it. Swap two labels' text and each one now states the other's value, and
    the page fails on the sentence a reader would have noticed.
    """
    findings: list[dict] = []
    for index, label in enumerate(bound):
        read = label.get('read')
        if read is None or not 0 <= int(read) < len(values):
            continue
        if int(read) in set(unmeasured):
            # A mark with no reading has nothing to compare against; its label says so
            # in words instead, which is the honest form.
            continue
        value = float(values[int(read)])
        stated = [abs(float(token)) for token in numbers_in(_record_text(label))]
        if not any(abs(one - value) <= max(0.05, abs(value) * 0.005) for one in stated):
            findings.append({
                'code': 'figure-label-misbound', 'severity': 'blocker',
                'path': f'{path}.labels[{index}]',
                'node': label.get('node'), 'read': int(read),
                'expected': round(value, 6), 'stated': stated[:6],
                'message': (
                    f'{path}.labels[{index}]: 标签「{str(label.get("text") or label.get("label") or "")[:24]}」'
                    f'声称注释第 {int(read) + 1} 个读法，那个读法算出 {value:g}，'
                    f'而标签里写的数字是 {stated or "（没有数字）"} —— 数和名不是一回事'),
            })
    return findings


def check_label_geometry(bound: list[dict], layers: list[dict],
                         path: str) -> list[dict]:
    """The geometric half: a label must be nearest the mark of its own node.

    The p06 defect in one sentence: two labels, both about the right numbers, each
    sitting in front of the other's bar. Every value check passed, because every
    value was correct. This asks a question about *position*, and it is the only
    check in the engine that can tell a mis-bound label from a correct one when both
    labels are individually true.

    **Row-laid marks are judged by row, not by distance.** A horizontal bar's length
    *is* its value, so a label placed after a short bar's end can sit well inside a
    long bar's rectangle — on p03 the 「其中生成式」 label sat 41pt from the 2523 bar's
    outline and 53pt from its own 339 bar, and the nearest-mark rule called it
    mis-bound. The label was in the right row; the measure was reading two dimensions
    where the figure only has one.

    When no two marks overlap vertically — which is exactly what "rows" means — the
    row a label falls in *is* its owner, and no distance test is needed. When marks do
    overlap vertically (a ridge's peaks, a slope's points) the horizontal distance is
    back, because there the marks really are side by side.
    """
    findings: list[dict] = []
    marks = [layer for layer in layers
             if layer.get('markIndex') is not None and not layer.get('markGhost')]
    if not marks or not bound:
        return findings
    row_laid = _rows_are_disjoint(marks) and _marks_span_measure(marks)
    for index, label in enumerate(bound):
        layer = label.get('layer')
        if not layer:
            continue
        slot = int(label.get('slot') or 0)
        own = [mark for mark in marks if int(mark['markIndex']) == slot]
        if not own:
            continue
        if row_laid:
            owner = _row_owner(layer, marks)
            if owner is not None and int(owner['markIndex']) != slot:
                findings.append({
                    'code': 'figure-label-misbound', 'severity': 'blocker',
                    'path': f'{path}.labels[{index}]',
                    'node': label.get('node'), 'slot': slot,
                    'nearestSlot': int(owner['markIndex']),
                    'rule': 'row',
                    'message': (
                        f'{path}: 标签「{str(label.get("text") or label.get("label") or "")[:24]}」'
                        f'绑在节点 {label.get("node")} 的第 {slot + 1} 根，但它落在第 '
                        f'{int(owner["markIndex"]) + 1} 根那一行里 —— 数对了，贴错了'),
                })
            continue
        nearest = min(marks, key=lambda mark: _box_gap(layer, mark))
        if int(nearest['markIndex']) != slot:
            findings.append({
                'code': 'figure-label-misbound', 'severity': 'blocker',
                'path': f'{path}.labels[{index}]',
                'node': label.get('node'), 'slot': slot,
                'nearestSlot': int(nearest['markIndex']),
                'ownGap': round(_box_gap(layer, own[0]), 3),
                'nearestGap': round(_box_gap(layer, nearest), 3),
                'message': (
                    f'{path}: 标签「{str(label.get("text") or label.get("label") or "")[:24]}」'
                    f'绑在节点 {label.get("node")} 的第 {slot + 1} 根，但离它最近的标记是'
                    f'第 {int(nearest["markIndex"]) + 1} 根 —— 数对了，贴错了'),
            })
    return findings


def _rows_are_disjoint(marks: list[dict]) -> bool:
    """True when the marks are stacked in rows instead of standing side by side.

    "Row-laid" is measured, not declared: sort the marks by y and ask whether any
    two consecutive ones share vertical extent. A bar chart's rows do not; a ridge's
    peaks and a slope's points all share one horizontal band.

    **A column of small marks is not a row of bars (R25 §3, found on a real book).**
    The y-only test above answers "do the marks overlap vertically" and calls a *yes* a
    row layout. A slope's dots are 11pt tall and sit at y = 281.6 / 350.0 / 368.6 / 393.5 /
    312.7 — no two overlap, so this returned `True`, `check_label_geometry` fell into the
    row branch, `_row_owner` found no single row containing a label's centre, and the page
    collected **two `figure-label-misbound` blockers on labels that were correctly bound**
    (the render shows each label sitting directly above its own dot).

    Rows and columns are the same fact rotated: two marks are in a row when they are
    separated **horizontally** and overlap vertically. The conjunction I tried first —
    "overlap vertically AND are separated horizontally" — is wrong, and the measurement
    says so: `seventh-subject p05-window` draws a three-row bar whose rows overlap
    vertically not at all but whose *x* ranges all start at the same edge, and requiring
    horizontal separation there re-classified a genuine row chart as "not rows" and produced
    a **new** `figure-label-misbound` on a page that had none. So the test stays the y-only
    one.

    **What actually went wrong on the slope page is a different question:** a column of
    dots is not row-laid, and the y-only test answers "no vertical overlap" for both a
    column of dots and a stack of bars. The distinguishing fact is not overlap but
    **uniform horizontal extent**: a bar chart's marks each span the measure horizontally,
    while a slope's dots are points on a shared axis. That test is `_marks_span_measure`
    below, and it is what `check_label_geometry` consults before entering the row branch.
    """
    ordered = sorted(marks, key=lambda mark: float(mark.get('y') or 0))
    for previous, current in zip(ordered, ordered[1:]):
        gap = float(current.get('y') or 0) - (float(previous.get('y') or 0)
                                              + float(previous.get('h') or 0))
        if gap < -0.5:
            return False
    return True


def _marks_span_measure(marks: list[dict]) -> bool:
    """Do the marks each span most of the measure, the way a row chart's bars do?

    **A row chart's mark is a bar: it starts at the axis and runs out to its value, so every
    mark covers nearly the figure's full width.** A slope's marks are dots (11pt wide), a
    ridge's are triangles (narrower than the plot), and a bubble's are circles. When the
    marks are points rather than bars, "the row a label falls in" is not a fact the geometry
    contains, and `check_label_geometry` has to use distance.

    Measured, not declared: the median mark width against the union's width. A row chart's
    median bar covers all of it; a column of dots covers a few percent.
    """
    if len(marks) < 2:
        return False
    widths = sorted(float(mark.get('w') or 0) for mark in marks)
    union = (max(float(mark.get('x') or 0) + float(mark.get('w') or 0) for mark in marks)
             - min(float(mark.get('x') or 0) for mark in marks))
    if union <= 0:
        return False
    median = widths[len(widths) // 2]
    return (median / union) >= 0.5


def _row_owner(label: dict, marks: list[dict]) -> dict | None:
    """The mark whose row contains the label's optical centre, if exactly one does."""
    centre = float(label.get('y') or 0) + float(label.get('h') or 0) / 2
    holder = [mark for mark in marks
              if float(mark.get('y') or 0) - 0.5
              <= centre
              <= float(mark.get('y') or 0) + float(mark.get('h') or 0) + 0.5]
    if len(holder) != 1:
        return None
    return holder[0]


def _box_gap(a: dict, b: dict) -> float:
    """Distance from a label's centre to the nearest point of a mark's box.

    Not centre-to-centre. Bars in one figure have wildly different lengths, so the
    centre of a short bar sits close to a long neighbour's centre while the label
    inside it is nowhere near that neighbour. The question the check asks is "which
    mark is this label *on*", and the honest measure of that is how far the label is
    from the mark's own outline: zero for a label inside the mark, one row-gap for a
    label under it, and a whole slot for anything that belongs to a neighbour.
    """
    ax = float(a.get('x') or 0) + float(a.get('w') or 0) / 2
    ay = float(a.get('y') or 0) + float(a.get('h') or 0) / 2
    bx, by = float(b.get('x') or 0), float(b.get('y') or 0)
    bw, bh = float(b.get('w') or 0), float(b.get('h') or 0)
    dx = max(bx - ax, 0.0, ax - (bx + bw))
    dy = max(by - ay, 0.0, ay - (by + bh))
    return (dx * dx + dy * dy) ** 0.5


def check_label_drawn(bound: list[dict], layers: list[dict], prefix: str,
                      path: str) -> list[dict]:
    """The figure was given labels; did any of them reach the page?

    **The gap this closes, measured in R25 §3.** `check_label_coverage` above asks "were
    *all* the marks labelled" and reads `bound` — the *declaration*. A renderer that reads a
    different key set than the block was authored with draws **none** of them, and every
    declaration-side check still passes, because the declarations are fine. On
    `seventh-subject p04-wait` (encoding search chose `slope`, block authored ridge keys) the
    page rendered four dots, a polyline and a ruler with **no label anywhere**, and the audit
    returned **100 / 0 blocker**. A page can be that empty and score full marks only if
    nothing looks at the page.

    So this asks it on the *emitted layers*: of the labels that were bound, how many layers
    with `forNode` / `forSlot` did the drawing actually produce? A figure with labels and no
    labelled layers is a blocker — the numbers are on the page with nothing naming them, and
    the form that swallowed them is the form the search picked.

    It is deliberately a blocker and not a major: an unlabelled figure is not a style choice,
    it is the page failing to say what its marks are.
    """
    declared = [label for label in bound if label.get('slot') is not None]
    if not declared:
        return []
    emitted = 0
    for layer in layers:
        raw = layer.get('_raw') if isinstance(layer, dict) else None
        raw = raw or layer if isinstance(layer, dict) else {}
        if raw.get('forNode') is None and raw.get('forSlot') is None:
            continue
        text = str(raw.get('text') or '').strip()
        if text:
            emitted += 1
    if emitted:
        return []
    return [{
        'code': 'figure-labels-not-drawn', 'severity': 'blocker',
        'path': f'{path}.labels',
        'declared': len(declared), 'drawn': 0,
        'message': (f'{prefix}: 声明了 {len(declared)} 个标签，画面上一个都没画出来 —— '
                    '这组数字在页面上了，但没有一个字说它们是什么。'
                    '（多半是编码搜索换了画法，而各画法读的标签键不同）'),
    }]


def check_label_coverage(bound: list[dict], proposal: 'Proposal',
                         path: str) -> list[dict]:
    """A figure that labels some of its marks and not the rest.

    Two of three bars labelled reads as "the third is the remainder" — a claim about
    the data the page never made. A major rather than a blocker because it is
    sometimes honest (a scale that annotates a subset deliberately); what it may not
    be is silent.
    """
    groups = proposal.raw.get('group')
    total = len(groups) if isinstance(groups, list) and groups else len(proposal.nodes)
    reads = proposal.args.get('n')
    if isinstance(reads, list):
        total = len(reads)
    labelled = {int(label.get('slot') or 0) for label in bound}
    if not bound or len(labelled) >= total:
        return []
    missing = [index + 1 for index in range(total) if index not in labelled]
    return [{
        'code': 'figure-label-partial', 'severity': 'major',
        'path': f'{path}.labels',
        'labelled': len(labelled), 'total': total, 'missing': missing,
        'message': (f'{path}: {total} 根标记只标了 {len(labelled)} 根（缺第 '
                    f'{"、".join(str(i) for i in missing)} 根）—— 未标的那些会被'
                    '读成「其他」，而这一句页面并没有说'),
    }]


# ------------------------------------------------------------------ compute --

def _compute(proposal: Proposal, graph: ContentGraph, path: str) -> list[float]:
    """The rule, and nothing else: evidential values from the graph."""
    rule, args = proposal.rule, proposal.args
    nodes = [graph.node(item) for item in proposal.nodes]
    if any(node is None for node in nodes):
        raise FigureError('figure-encoding-undeclared',
                          f'{path}.nodes: a node disappeared between parse and compute')

    if rule == 'sum':
        if str(args.get('of') or 'weight') != 'weight':
            raise FigureError('figure-encoding-undeclared',
                              f'{path}.rule: sum() sums node weights; '
                              f'got sum({args.get("of")})')
        # One value per *mark*: the marks are the nodes, so a mark's value is its
        # own weight. Summing a group into one number is what `ratio` and the
        # grouped form below are for.
        per = [float(node.weight) for node in nodes]
        if proposal.raw.get('group'):
            groups = proposal.raw['group']
            if not isinstance(groups, list):
                raise FigureError('figure-encoding-undeclared',
                                  f'{path}.group: must be a list of node-id lists')
            out = []
            for group in groups:
                members = [str(item) for item in group] if isinstance(group, list) else []
                total = 0.0
                for member in members:
                    node = graph.node(member)
                    if node is None:
                        raise FigureError(
                            'figure-encoding-undeclared',
                            f'{path}.group: "{member}" is not a declared node')
                    total += float(node.weight)
                out.append(total)
            return out
        return per

    if rule == 'count':
        if proposal.raw.get('group'):
            groups = proposal.raw['group']
            return [float(len(group)) for group in groups if isinstance(group, list)]
        return [float(len(nodes))]

    if rule == 'number':
        index = args.get('n', 0)
        pattern = str(args.get('pattern') or '')
        # One read per mark. A list of reads *defines* the mark set: D4 states three
        # separate benchmark gaps in one sentence, so three marks read the same node
        # in three different ways. A bare read applies to every node, which is the
        # ordinary case of one node per mark.
        reads = index if isinstance(index, list) else None
        targets = reads if reads is not None else [index] * len(nodes)
        values: list[float] = []
        for slot, read in enumerate(targets):
            node = nodes[min(slot, len(nodes) - 1)]
            if pattern and pattern != 'text' and pattern not in node.text:
                raise FigureError(
                    'figure-number-missing',
                    f'{path}.rule: "{pattern}" does not occur in node {node.id}; '
                    'number() would silently read a different number',
                    {'node': node.id, 'pattern': pattern})
            if read is UNMEASURED:
                # The sentence states a direction ("几乎无提升甚至略降") and no
                # magnitude. The mark is drawn — the group exists and hiding it would
                # be the p08 defect — but it carries no reading, and 0.0 is *not* a
                # reading: it is the placeholder that lets the scale place a point.
                # Every check downstream is told to skip it.
                proposal.unmeasured.add(slot)
                values.append(0.0)
                continue
            values.append(_read_number(numbers_in(node.text), read, node.id, path,
                                       sentence=node.text))
            # **The read is checked for *kind*, not only for success (R17 T1 ③).**
            #
            # `diagnose_number_reads` was written in R14 and never called by the engine:
            # `_r14_selfcheck` M2 asserted on it directly, the propose layer printed it,
            # and no page was ever refused because of it. The Director's ruling 5 ③
            # promotes the three diagnostics to audit codes, which means the engine has
            # to be the one asking — a diagnostic only the test suite can see is a
            # promise about a check rather than a check.
            #
            # Raised here, where the sentence and the axis are both in hand, and attached
            # to the proposal so `build_figure` can turn it into a finding. The severity
            # travels with the diagnosis: a *drift* read is a blocker (it states a
            # quantity of another kind), a *positional* read is info (it is a warning
            # about the form, not a claim about today's value), and a *named-missing* is
            # a blocker (the name the author asked for does not exist, so the value came
            # from somewhere else or nowhere).
            for diagnosis in diagnose_number_reads(
                    node.text, read, context=f'{path}.mark[{slot}]',
                    measure=proposal.measure, unit=str((proposal.scale or {}).get('unit') or '')):
                proposal.readDiagnostics.append({**diagnosis, 'slot': slot,
                                                 'node': node.id})
        return values

    if rule == 'ratio':
        a, b = int(args.get('a') or 0), int(args.get('b') or 1)
        if len(nodes) <= max(a, b):
            raise FigureError(
                'figure-encoding-undeclared',
                f'{path}.rule: ratio({a},{b}) needs at least {max(a, b) + 1} nodes, '
                f'got {len(nodes)}')
        top = float(nodes[a].weight)
        bottom = float(nodes[b].weight)
        if bottom == 0:
            raise FigureError('figure-encoding-undeclared',
                              f'{path}.rule: ratio({a},{b}) divides by zero')
        return [top / bottom]

    raise FigureError('figure-encoding-undeclared',
                      f'{path}.rule: "{rule}" has no implementation')


# --------------------------------------------------- scale + reverse measure --

# A figure may not put two different populations on one scale. Drawing three
# percentages on one axis asserts they are comparable; if they came from different
# groups, nothing on the page says so and the reader supplies the false premise.
TOLERANCE = 0.005           # 0.5% of the domain, as the brief specifies


# ------------------------------------------------------- derived series (R25) --
#
# **`difference` and `ratio` are not encodings the label can invent; they are series the
# numbers have to produce first.** `内核-编码搜索-v1.md §2.2` says so in one line ("差分/比率
# 编码必须先由数值层算出差分序列，再走同一条规则"), and until R25 both ids existed only as a
# rejection branch in `encoding.geometry` — the search could name them and could never score
# them.
#
# **Why the computation lives here and not in `encoding.py`.** The project's second rule is
# "预算和消费者必须读同一个数". `encoding.search` consumes a series; if it also *derived* the
# series, then the number a page is drawn from and the number its rejection reason quotes
# would be computed by two different callers, and the first page where they disagree would
# be the one nobody checked. So `figures.derive_series` computes, `encoding` consumes, and
# `compose` passes the result through the same `search` call every other encoding goes
# through.
DERIVED_SERIES = ('difference', 'ratio')


def derive_series(values, kind: str) -> dict:
    """The derived series for `kind`, and the baseline a reader needs to read it back.

    **`difference`** — first differences, `v[i] − v[i−1]`, keeping one fewer point. The
    baseline is 0 (no change) and it is *the content*: a series `0, 0, 4, 9, 18` becomes
    `0, 4, 5, 9`, whose peak is no longer the last point but the last *step*. That is the
    claim "the rise is accelerating" made as geometry rather than as a sentence.

    **`ratio`** — each value over the one before it, `v[i] / v[i−1]`. The baseline is 1.0
    (unchanged), not 0. A ratio needs a non-zero predecessor; a zero base makes the ratio
    undefined rather than infinite, so those slots are marked `unmeasured` instead of being
    given a number nobody could defend.

    **Both drop to `spread`-checkable series, and both keep the axis honest.** The returned
    `values` carry the sign (a difference can be negative — that is what a fall looks like),
    which is why this cannot be `abs()`. `zeroIsMeaningful` records whether the derived
    series' zero means "nothing changed" (difference) or "no ratio" (ratio with a zero base).

    Returns `{values, baseline, unit, kind, unmeasured, note}`. `values` is `[]` when there
    is nothing honest to derive — one value has no difference, and a single point has no
    ratio — and the caller records that as the rejection reason rather than drawing it.
    """
    numbers = [float(value) for value in values]
    if kind not in DERIVED_SERIES:
        raise FigureError('figure-encoding-undeclared',
                          f'{kind} is not a derived series; expected one of '
                          f'{list(DERIVED_SERIES)}')
    if len(numbers) < 2:
        return {'values': [], 'baseline': 0.0, 'kind': kind, 'unmeasured': [],
                'unit': '', 'note': f'{len(numbers)} 个值没有前后项，差分与比率都无从谈起'}
    if kind == 'difference':
        series = [b - a for a, b in zip(numbers, numbers[1:])]
        return {'values': series, 'baseline': 0.0, 'kind': 'difference',
                'unmeasured': [], 'unit': 'Δ',
                'note': (f'{len(numbers)} 个值的一阶差分（{len(series)} 个），基线 0 = 没有变化；'
                         '图形读的是每一步的大小，不是总量')}
    series: list[float] = []
    unmeasured: list[int] = []
    for index, (base, value) in enumerate(zip(numbers, numbers[1:]), 1):
        if base == 0:
            # A ratio over a zero base is undefined, not infinite. Slots that cannot be
            # computed are named, and `symbolicUnmeasurable` lets the page say why — the
            # alternative is a 0 that reads as "the ratio collapsed".
            unmeasured.append(index - 1)
            series.append(0.0)
            continue
        series.append(value / base)
    return {'values': series, 'baseline': 1.0, 'kind': 'ratio',
            'unmeasured': unmeasured, 'unit': '×',
            'note': (f'{len(numbers)} 个值的相邻比率（{len(series)} 个），基线 1.0 = 持平'
                     + (f'；第 {[i + 1 for i in unmeasured]} 项基线为 0，比率无定义'
                        if unmeasured else ''))}


def _domain(proposal: Proposal, values: list[float], path: str) -> dict:
    """The scale's domain: declared in the proposal, defaulted from the rule.

    ``max`` is only inferable for `number` and `ratio`, where the unit is a
    percentage the scale can close at 100. A weight sum has no natural ceiling, so
    `'auto'` is the honest default — the scale ends where the evidence ends and the
    tallest mark is the heaviest node, which is a claim a reader can check.
    """
    raw = dict(proposal.scale or {})
    unit = str(raw.get('unit') or '')
    domain = raw.get('domain')
    if isinstance(domain, dict):
        return {'min': float(domain.get('min') or 0.0),
                'max': domain.get('max', 'auto'),
                'unit': unit}
    return {'min': 0.0, 'max': 'auto', 'unit': unit}


def build_figure(proposal: Proposal, graph: ContentGraph | None, *,
                 x: float, y: float, w: float, h: float,
                 axis: str = 'y', path: str = 'figure') -> FigureResult:
    """Steps 1–4, in order, with the reverse measurement last.

    ``axis='y'`` means the value is carried by a **height** (a peak, a column);
    ``axis='x'`` means it is carried by a **length** (a bar). The scale is measured
    along that axis, and so is the recovered value — which is why a bar chart and a
    mountain range go through one function and one check.
    """
    if proposal.channel == 'area':
        raise FigureError(
            'figure-encoding-undeclared',
            f'{path}.channel: area encodings are not supported — area grows as the '
            'square of a linear size, so a 2× value would need a 1.41× side and the '
            'reader would see 2×. Declare height or length.',
            {'channel': 'area', 'path': f'{path}.channel'})

    # 1. the value comes from the graph
    #
    # **A missing content graph is not a rule with no output.** These are two different
    # failures with two different fixes, and until R13 they produced the same sentence:
    # `rule sum produced no values`. A page whose deck never declared `content` got that
    # message, went looking at its `rule`, and found nothing wrong — the rule was fine;
    # there was no graph to read. That is exactly the "diagnostics must let a stranger
    # agent self-correct" requirement (§5.1), and the fix belongs in the message.
    #
    # The smoke deck in `out/transfer-smoke/` hit this on first run: its proposal was
    # correct and its `deck.content` was absent, and the reported cause pointed at the
    # rule. A diagnostic that names the wrong cause costs an agent more than silence,
    # because it sends it to edit something that is not broken.
    if graph is None:
        raise FigureError(
            'figure-encoding-undeclared',
            f'{path}: 这个图形声明了 rule「{proposal.rule}」，但本 deck 没有 content graph '
            f'可读 —— 数值来自 content graph，不是来自 proposal。两种修法：'
            f'(a) 在 deck 里声明 {{"deck": {{"content": "content.json"}}}} 并让该文件包含'
            f'节点 {list(proposal.nodes)[:3]}（每个节点带 weight/number）；'
            f'(b) 若本页不该用派生图形，把 blocks 里这个 figure 换成手写的 '
            f'{{"kind": "chart"}} 或 "bars"。注意 rule 本身没有错，不要改它。',
            {'path': path, 'nodes': list(proposal.nodes)[:6],
             'reason': 'no content graph'})
    values = _compute(proposal, graph, path)
    if not values:
        raise FigureError(
            'figure-encoding-undeclared',
            f'{path}: rule「{proposal.rule}」在节点 {list(proposal.nodes)[:3]} 上读不到值 —— '
            f'content graph 存在，但这几个节点没有该 rule 需要的字段。'
            f'`sum(weight)` 要求每个节点有 weight；`count(nodes)` 要求节点存在；'
            f'`number(text,N)` 要求该节点的 text 里至少有 N+1 个数字。'
            f'先打印这些节点看它们有什么，再决定改 rule 还是补字段。',
            {'path': path, 'rule': proposal.rule,
             'nodes': list(proposal.nodes)[:6], 'reason': 'rule read nothing'})
    reads = (proposal.args or {}).get('n')
    if (len(values) != len(proposal.nodes)
            and not proposal.raw.get('group')
            and not isinstance(reads, list)):
        # One node may legitimately feed several marks: D4 states three separate
        # benchmark gaps in one sentence, and a page ranking them needs three marks
        # from one node. That case is declared by a *list* of reads, so a count
        # mismatch is only an error when no such declaration was made.
        raise FigureError(
            'figure-encoding-undeclared',
            f'{path}: {len(proposal.nodes)} nodes produced {len(values)} values — '
            'every mark needs exactly one number, or the marks do not stand for '
            'the nodes',
            {'nodes': len(proposal.nodes), 'values': len(values)})

    # 2. the scale maps values onto geometry
    domain = _domain(proposal, values, path)
    units = float(h if axis == 'y' else w)
    origin = (x, y + h) if axis == 'y' else (x, y + h / 2)
    # The scale is fitted to the *measured* values only. An unmeasured mark carries a
    # 0.0 placeholder so the lattice has somewhere to put it, and letting that
    # placeholder set the domain minimum would let an absent reading narrow the axis
    # that the present readings are drawn on.
    fitted = [float(value) for index, value in enumerate(values)
              if index not in proposal.unmeasured] or list(map(float, values))
    scale = operators.scale_by(
        fitted, domain={'min': domain['min'], 'max': domain['max']},
        units=units, origin=origin, axis=axis,
        ticks=int((proposal.scale or {}).get('ticks') or 4),
        unit=domain['unit'],
        # An axis that spans zero needs a tick *on* zero, and dividing the domain
        # evenly rarely produces one: −5..40 with four ticks lands at −5 / 6.25 /
        # 17.5 / 28.75 / 40, so the zero line — the one landmark the page is arguing
        # about — has no number on it. `step` names the value the lattice walks in; the
        # ticks are snapped onto whole multiples of it, so a page can ask for
        # −5 / 0 / 20 / 40 while the lattice stays one linear map.
        step=(proposal.scale or {}).get('step'))
    # Placement for every mark, measured or not, on that one fitted lattice. The
    # formula subtracts the domain's *floor* rather than zero, so a value below zero is
    # a legal position on an axis that starts below zero; the `max(0.0, …)` only holds
    # a value that is below the floor at the floor, where it would be drawn anyway.
    extents = [max(0.0, scale['units'] * (float(value) - scale['domain']['min'])
                   / (scale['domain']['max'] - scale['domain']['min']))
               for value in values]
    scale['extents'] = [round(extent, 6) for extent in extents]
    scale['valueOf'] = [round(operators.value_of(scale, extent), 6)
                        for extent in extents]

    # 3. read the geometry back — from the *emitted* extents, not the request
    recovered = [operators.value_of(scale, extent) for extent in scale['extents']]

    # 4. compare. The error is expressed as a share of the domain, because that is
    # the quantity a reader can see: 1 unit of domain on a 0–7 axis is a seventh of
    # the band, and 1 unit on a 0–100 axis is a hairline.
    span = scale['domain']['max'] - scale['domain']['min']
    findings: list[dict] = []
    errors: list[float] = []
    for index, (declared, back) in enumerate(zip(values, recovered)):
        if index in proposal.unmeasured:
            errors.append(0.0)
            continue
        error = abs(back - declared) / span if span else 0.0
        errors.append(error)
        if error > TOLERANCE:
            findings.append({
                'code': 'figure-encoding-mismatch',
                'severity': 'blocker',
                'path': f'{path}.encodes[{index}]',
                'mark': proposal.mark,
                'node': proposal.nodes[index] if index < len(proposal.nodes) else '',
                'declared': round(declared, 6),
                'recovered': round(back, 6),
                'delta': round(back - declared, 6),
                'deltaShare': round(error, 6),
                'message': (
                    f'第 {index + 1} 个标记声明 {declared:g}，几何反推 {back:.4f}，'
                    f'差 {back - declared:+.4f}，占量程 {error * 100:.2f}%'),
            })
    # **The promoted read diagnostics become findings here** (R17 T1 ③).
    #
    # They are emitted after the reverse check because they are a different question:
    # `figure-encoding-mismatch` asks "did the mark land where the value says", while
    # these ask "was the value the right *kind* of quantity for this axis". A page can
    # pass the first and fail the second — that was R13's p06b, where 60% and a year
    # were read onto a 0–5400 parameter axis and every value sat inside the domain.
    #
    # No de-duplication against `figure-encoding-mismatch` is needed: a drifted read is
    # drawn where its own value puts it, so the geometry agrees with the declaration and
    # the mismatch is silent. One cause, one code, by construction rather than by a
    # filter.
    for diagnosis in proposal.readDiagnostics:
        # The code is written as a literal for each branch rather than read out of the
        # diagnosis, so `scripts/_codes.py` — which scans for the *form* the engine emits
        # a code in — can see all three. A `code: diagnosis['diagnostic']` line would make
        # the promotion invisible to the tool that counts codes, which is the one reading
        # the Director's ruling asks for.
        name = str(diagnosis.get('diagnostic') or '')
        if name == 'figure-number-drift':
            code = 'figure-number-drift'
        elif name == 'figure-number-named-missing':
            code = 'figure-number-named-missing'
        else:
            code = 'figure-number-positional'
        findings.append({
            'code': code,
            'severity': str(diagnosis.get('severity') or 'info'),
            'path': f'{path}.mark[{diagnosis.get("slot", 0)}]',
            'mark': proposal.mark,
            'node': diagnosis.get('node', ''),
            'read': diagnosis.get('read'),
            'message': str(diagnosis.get('message') or ''),
            **(diagnosis.get('evidence') or {}),
        })
    # **Five positional reads on one page are one habit, and are charged once** (R18 §2
    # ruling 3).
    #
    # The count is taken here — per figure, which is per page in this engine, because
    # `build_figure` is called once for each figure block and a page with two figures gets
    # two calls. A page with two figures that each made three positional reads has made six,
    # and merging inside the call would miss it. So the *page-level* merge lives in
    # `audit._check_positional_merge`, which sees the whole page; this is the per-figure
    # half: when one figure alone reaches the threshold, its own rows are tagged and one
    # minor stands in for them.
    positional = [finding for finding in findings
                  if finding.get('code') == 'figure-number-positional']
    if len(positional) >= POSITIONAL_MERGE_AT:
        for finding in positional:
            finding['merged'] = True
        first = positional[0]
        findings.append({
            'code': 'figure-number-positional',
            'severity': 'minor',
            # Written as a literal so `scripts/_codes.py` still sees a code it knows; the
            # diagnostic key carries the new name for the self-check and the evidence board.
            'diagnostic': 'figure-number-positional-merged',
            'path': f'{path}.proposal.rule',
            'mark': proposal.mark,
            'node': '',
            'read': first.get('read'),
            'mergedCount': len(positional),
            'message': (
                f'{path}: 这张图有 {len(positional)} 处 `number(text, N)` 按位置取数 —— '
                '位置不是量名，句子增删一个数就会漂移到别的量上。'
                f'同页 ≥{POSITIONAL_MERGE_AT} 处合并计 1 条 minor（逐条仍列在下面）。'
                f"改用按量名取数：number(text,'{proposal.scale.get('unit') or proposal.measure or '量名'}')，"
                '量名取节点原文里的说法。'),
        })
    return FigureResult(proposal=proposal, values=values, scale=scale,
                        recovered=recovered, errors=errors, findings=findings)


def same_population(one: str, other: str) -> bool:
    """Are these two declarations the same base, in the sense the figure checks use?

    One function for both callers — the figure's own ``check_populations`` and the
    page-level column check — so a sentence about *one* population cannot pass one
    test and fail the other. The comparison is the trimmed string, and an empty
    declaration is *not* equal to anything: "did not say" and "said X" are different
    claims, and the column check reports them differently.
    """
    left = str(one or '').strip()
    right = str(other or '').strip()
    if not left or not right:
        return False
    return left == right


def check_populations(proposals: list[Proposal], path: str) -> None:
    """Refuse to put two populations on one scale.

    This is the p08 defect stated as a rule. Three percentages — 35% for new staff,
    14% for the workforce, ~0% for experienced staff — were all measured on *one*
    company's 5000 support agents, so drawing them on one axis is honest. Salaries
    from one firm and defect rates from another on the same axis would not be: the
    bars would invite a comparison the data never made.
    """
    seen: dict[str, str] = {}
    for proposal in proposals:
        population = proposal.population.strip()
        if not population:
            continue
        other = seen.get(population)
        if other is not None and other != proposal.mark:
            # Same string: one population, any number of marks. Different strings
            # sharing a scale is caught below.
            continue
        seen.setdefault(population, proposal.mark)
    if len({item for item in seen}) > 1:
        raise FigureError(
            'figure-domain-mixed',
            f'{path}: {len(seen)} different populations would share one scale '
            f'({"; ".join(f"{k} ← {v}" for k, v in seen.items())}) — a shared axis is '
            'the claim that the numbers are comparable, and they are not',
            {'populations': dict(seen)})


# ------------------------------------------------ unmeasured, in the open --
# `unmeasured` is the only declaration in the proposal language that removes a mark
# from every numeric check. Until round 8 that removal was silent: the reverse check
# skipped the slot, the label check skipped the slot, and nothing in the report said
# a slot had been exempted. That is the same shape as `if not units: return True` —
# an exemption the author declares and the checker accepts — one layer down.
#
# So the slot now owes three things, and each is checked where it can be seen:
#
#   1. a **reason**, in the proposal (``figures.parse_reasons``) — else
#      `figure-unmeasured-unreasoned`, blocker;
#   2. that reason **printed on the page**, matched as a normalised substring against
#      any text layer — else `figure-unmeasured-unstated`, blocker. A reason that
#      only exists in the JSON is a note to the author, not to the reader;
#   3. a fixed **major** finding, every time, naming the node, the slot and the
#      reason. It costs score and it appears in the report. A page may have no
#      quantity for a group; it may not quietly have none.
#
# The check does not ask whether the node "has a number" — D19 contains 14% *and*
# 「几乎无提升」, so a tempting "does it contain digits" filter would fail the exact
# node that forced this feature. It asks whether the page *said* why, which is a fact
# about the page; whether the reason is *good* is the author's business.

def _reason_texts(reason: str) -> list[str]:
    """The forms a reason is allowed to take on the page.

    The declared reason is prose with its own punctuation; the page sets it as a
    caption, a status line or a sentence inside a standfirst. Matching is exact after
    folding case, width, spacing and separators — the same folding the label binding
    uses, so "一个人" and "一个人" are the same and "无可用数据，按 0 处理" and
    "无可用数据按0处理" are the same. Nothing shorter than a handful of characters
    is accepted as "stated": a two-character reason would match by accident.
    """
    folded = _norm(reason)
    return [folded] if len(folded) >= 4 else []


def check_unmeasured(bound: list[dict], proposal: 'Proposal', layers: list[dict],
                     path: str) -> list[dict]:
    """Every obligation an unread slot owes, checked against the page.

    ``layers`` is the emitted geometry, which is where the truth about "is this on the
    page" lives: both the sentence and the interval ends have to be *type*, not fields.

    The four obligations, in the order a reader would meet them:

    1. **a reason** — else `figure-unmeasured-unreasoned`, blocker;
    2. **that reason printed** — else `figure-unmeasured-unstated`, blocker;
    3. **an interval declared** — else `figure-unmeasured-range`, blocker. Without it
       the mark has to be drawn *somewhere*, and in the height channel every position
       is a number;
    4. **the interval's ends printed** — else `figure-unmeasured-unstated` again, not a
       new code. The ends are part of the same sentence to the reader ("−2 到 +2"), and
       an interval cited only in the JSON is the same defect as a reason cited only in
       the JSON.

    And one finding that costs nothing: `figure-mark-unmeasured`, now **info**. Round 8
    priced it as a major, which created a product-level reverse incentive — drawing
    "we do not know" cost 12 points and *deleting the group from the chart* cost 0, so
    the cheapest way to a high score was to hide the uncertainty. What deserves the
    penalty is the lie, not the admission. Visibility is now carried by geometry
    instead: the mark has to be drawn as a declared interval, inside the ruler, with
    both ends on the page, and `figure-mark-offscale` refuses any unread mark that
    leaves the band. An exemption is no longer free — it is just no longer *charged*.

    Returns findings only. A page with no unmeasured slot returns nothing at all.
    """
    findings: list[dict] = []
    slots = sorted(int(slot) for slot in (proposal.unmeasured or ()))
    if not slots:
        return findings

    texts = [str(layer.get('text') or '') for layer in layers
             if str(layer.get('kind') or '') == 'text']
    printed = _norm(' '.join(texts))
    # The interval ends are matched against the *unfolded* text, because `_norm` folds
    # away exactly the glyph that carries the sign: a criterion that ran on the folded
    # string could not tell −2 from 2, which on an interval straddling zero is the whole
    # question.
    verbatim = ' '.join(texts)
    nodes = _slot_nodes(proposal)
    problems = {int(item.get('slot')): item
                for item in (proposal.rangeProblems or ())
                if item.get('slot') is not None}

    for slot in slots:
        reason = proposal.reason_for(slot)
        node = nodes[slot] if slot < len(nodes) else ''
        if not reason:
            findings.append({
                'code': 'figure-unmeasured-unreasoned', 'severity': 'blocker',
                'path': f'{path}.unmeasuredReasons[{slot}]',
                'node': node, 'slot': slot,
                'message': (f'{path}: 第 {slot + 1} 个标记（节点 {node}）声明为 unmeasured，'
                            '却没有写理由 —— 不参与反算的标记必须说明为什么没有读数'),
            })
            continue

        wanted = _reason_texts(reason)
        if not wanted or not any(form in printed for form in wanted):
            findings.append({
                'code': 'figure-unmeasured-unstated', 'severity': 'blocker',
                'path': f'{path}.unmeasuredReasons[{slot}]',
                'node': node, 'slot': slot, 'reason': reason,
                'message': (f'{path}: 第 {slot + 1} 个标记的理由「{reason[:32]}」'
                            '只写在 JSON 里，没有作为文字出现在页面上 —— '
                            '读者看到的是一根没有读数的标记，和一根没有解释的标记'),
            })
            continue

        interval = proposal.range_for(slot)
        problem = problems.get(slot)
        if interval is None:
            findings.append({
                'code': 'figure-unmeasured-range', 'severity': 'blocker',
                'path': f'{path}.unmeasuredRanges[{slot}]',
                'node': node, 'slot': slot,
                'problem': (problem or {}).get('kind', 'missing'),
                'message': (
                    f'{path}: 第 {slot + 1} 个标记（节点 {node}）没有读数，'
                    '却没有声明它可能落在哪一段 —— 高度通道里每一个位置都是一个值，'
                    '把它画在某个 y 上就是在说「它大约是这么多」。'
                    '写 "unmeasuredRanges": '
                    f'{{"{slot}": [lo, hi]}}，两端落轴内、lo != hi、且都印在页面上'),
            })
            continue
        if problem is not None:
            lo, hi = interval
            kinds = {
                'inverted': f'区间 [{lo:g}, {hi:g}] 上下颠倒 —— 区间有方向',
                'degenerate': (f'区间 [{lo:g}, {hi:g}] 两端相等 —— 那是一个点，'
                               '把无读数画成一个点就是把零换个说法'),
                'outside': (f'区间 [{lo:g}, {hi:g}] 超出轴范围 '
                            f'{[round(v, 6) for v in (problem.get("domain") or [])]} —— '
                            '裁掉一端等于偷偷缩小声明的不确定范围'),
                'unreadable': '区间写成了无法解析的形式 —— 需要两个数 [lo, hi]',
            }
            findings.append({
                'code': 'figure-unmeasured-range', 'severity': 'blocker',
                'path': f'{path}.unmeasuredRanges[{slot}]',
                'node': node, 'slot': slot, 'problem': problem.get('kind'),
                'range': [lo, hi],
                'message': f'{path}: 第 {slot + 1} 个标记（节点 {node}）'
                           f'{kinds.get(str(problem.get("kind")), "区间不合法")}',
            })
            continue

        lo, hi = interval
        ends = [lo, hi]
        missing_ends = [value for value in ends
                        if not _number_printed(value, verbatim)]
        if missing_ends:
            findings.append({
                'code': 'figure-unmeasured-unstated', 'severity': 'blocker',
                'path': f'{path}.unmeasuredRanges[{slot}]',
                'node': node, 'slot': slot, 'range': [lo, hi],
                'missing': missing_ends,
                'message': (
                    f'{path}: 第 {slot + 1} 个标记声明的区间是 [{lo:g}, {hi:g}]，'
                    f'但 {missing_ends} 没有印在页面上 —— '
                    '读者看到一段括注，却不知道它从哪到哪，'
                    '那和没有区间是一样的'),
            })
            continue

        # Everything the exemption owes is paid. The finding stays, because the report
        # is where a reader of the deck learns which groups have no reading; it no
        # longer costs a point, because the cost of honesty must not exceed the cost of
        # deleting the group.
        findings.append({
            'code': 'figure-mark-unmeasured', 'severity': 'info',
            'path': f'{path}.mark[{slot}]',
            'node': node, 'slot': slot, 'reason': reason,
            'range': [lo, hi],
            'message': (f'{path}: 第 {slot + 1} 个标记（节点 {node}）无可用读数，'
                        f'区间 [{lo:g}, {hi:g}]，理由：{reason}'),
        })
    return findings


def parse_absent(raw: dict, path: str) -> dict:
    """Read `markAbsent` into ``{slot: {'state': …}}`` — refusing text that is not a state.

    Two spellings are accepted because two are what authors write: a mapping keyed by slot
    (``{"2": "not-yet"}``) and a mapping whose values are objects
    (``{"2": {"state": "not-yet"}}``). A bare string for a one-slot figure is accepted too
    — the same tolerance `parse_reasons` extends, for the same reason: one slot has no
    ambiguity to disambiguate.

    **Nothing is refused here.** Like `parse_ranges` and unlike `parse_reasons`, this
    records rather than raises, and for the reason R8 wrote down: a declaration check that
    kills the geometry also kills every geometry check behind it. The obligations are
    enforced by `check_absent`, which runs where the drawn values exist — so a page with a
    bad `markAbsent` still draws, and still gets told, with the bar in front of it.

    The *vocabulary* is not validated here either. `parse_absent` keeps whatever the author
    wrote, because `check_absent` needs the offending string in order to quote it back:
    a message that says "not in the vocabulary" without saying what was written makes the
    author re-read their own JSON to find out.
    """
    declared = raw.get(MARK_ABSENT)
    table: dict[int, dict] = {}
    if declared is None:
        return table
    if isinstance(declared, str):
        table[0] = {'state': declared.strip().lower()}
        return table
    if isinstance(declared, dict):
        for key, value in declared.items():
            try:
                slot = int(key)
            except (TypeError, ValueError):
                continue
            if isinstance(value, dict):
                state = value.get('state') or value.get(MARK_ABSENT) or ''
                table[slot] = {'state': str(state).strip().lower(),
                               'label': str(value.get('label') or '')}
            else:
                table[slot] = {'state': str(value or '').strip().lower()}
        return table
    if isinstance(declared, list):
        for slot, value in enumerate(declared):
            if isinstance(value, dict):
                table[slot] = {'state': str(value.get('state') or '').strip().lower()}
            else:
                table[slot] = {'state': str(value or '').strip().lower()}
    return table


def check_absent(bound: list[dict], proposal: 'Proposal', values: list[float],
                 path: str) -> list[dict]:
    """Every zero-length mark owes a declared state, and a label that prints it.

    **Both failure modes reuse a code that already exists, and carry a diagnostic name
    of their own.** The 104 are frozen (G8) and this round adds no code — but the ruling
    asks for the check, so the honest mapping is to the two codes that already mean these
    two things:

    * **no declaration, or a state that is not in the vocabulary** →
      ``figure-encoding-undeclared`` (blocker), the code for "a mark whose meaning is not
      written down cannot be checked". A zero-width bar with nothing said about it is
      exactly that: an encoding whose meaning the reader supplies.
    * **declared, but this slot carries no label** → ``figure-unmeasured-unstated``
      (blocker), the code for "只写在 JSON 里，没有作为文字出现在页面上". Same defect, one
      device over: the page knows and the reader does not.
    * **declared with a valid state and a label** → no finding at all. The positive case
      costs nothing, the same way `figure-mark-unmeasured` costs nothing once its reason
      and interval are printed: what deserves the penalty is the lie, not the admission.

    The ``diagnostic`` key carries the specific name — ``figure-mark-absent-undeclared`` /
    ``figure-mark-absent-unlabelled`` — so a self-check and the round's evidence can count
    *this* device without the audit-code list growing. R14 did the same for the three
    number-read diagnostics; R15 §2 ruling 3 keeps that split (R17 decides promotion).

    **Zero is the only trigger.** A mark whose value is non-zero has no absent state to
    declare, and declaring one would be a claim about a bar that is visibly there — so a
    `markAbsent` on a measured, non-zero slot is refused rather than ignored. That
    direction matters: an ignored declaration is a comment, and this round exists because
    comments are not contracts.

    ``values`` comes from the rendered result, not from the proposal, for the same reason
    every other geometry check reads the result: the question is what got drawn.
    """
    findings: list[dict] = []
    declared = proposal.absent
    by_slot: dict[int, dict] = {}
    for label in (bound or []):
        slot = label.get('slot')
        if slot is None:
            continue
        by_slot.setdefault(int(slot), label)

    for slot, value in enumerate(values):
        if slot in (proposal.unmeasured or ()):
            # **An unread slot is not an absent one, and must not be charged twice.**
            #
            # `build_figure` gives an unmeasured mark a 0.0 *placeholder* so the lattice
            # has somewhere to put it, and that placeholder is exactly the value this
            # check is looking for — so without this guard every `unmeasured` mark would
            # owe `unmeasuredReasons` + `unmeasuredRanges` + `markAbsent`, three devices
            # for one fact. The first version of this function did that to p08's third
            # mark and reported a blocker on a page that had already declared it twice
            # over. One cause, one charge.
            #
            # The two devices are not interchangeable anyway: `unmeasured` says "we could
            # not measure it" and carries an interval; `markAbsent` says "it is zero, and
            # here is which kind of zero". A slot cannot want both.
            continue
        node = proposal.nodes[slot] if slot < len(proposal.nodes) else ''
        zero = abs(float(value)) <= 1e-9
        record = declared.get(slot)
        if not zero:
            if record is not None:
                findings.append({
                    'code': 'figure-encoding-undeclared', 'severity': 'blocker',
                    'diagnostic': 'figure-mark-absent-undeclared',
                    'path': f'{path}.markAbsent["{slot}"]', 'node': node,
                    'slot': slot, 'value': round(float(value), 6),
                    'state': record.get('state'),
                    'message': (f'{path}: 第 {slot + 1} 个标记声明了 markAbsent '
                                f'「{record.get("state")}」，但它的读数是 '
                                f'{float(value):g}，不是 0 —— '
                                '一个看得见的条形没有"缺失"可以声明；'
                                '删掉这条声明，或检查这一行的读数是不是错的'),
                })
            continue
        state = str((record or {}).get('state') or '').strip().lower()
        if record is None or state not in MARK_ABSENT_STATES:
            findings.append({
                'code': 'figure-encoding-undeclared', 'severity': 'blocker',
                'diagnostic': 'figure-mark-absent-undeclared',
                'path': f'{path}.markAbsent["{slot}"]', 'node': node,
                'slot': slot, 'value': 0.0, 'state': state,
                'message': (
                    f'{path}: 第 {slot + 1} 个标记（节点 {node or "?"}）的读数为 0，'
                    f'画成了零宽条，'
                    + ('却没有声明这意味着什么' if record is None
                       else f'而 markAbsent 是「{state}」，不在词表内')
                    + ' —— 零宽可以是"测了，是 0"，也可以是"这一项还不存在"，'
                    '还可以是"这一行在这里根本不适用"，'
                    '几种相反的断言画出来一模一样。'
                    f'在 proposal 里写 "markAbsent": {{"{slot}": "not-yet"}}，'
                    f'取值只能是 {list(MARK_ABSENT_STATES)}，并且这一行的标签要印在页上'),
            })
            continue
        label = by_slot.get(slot) or {}
        # **A label is whatever the form calls it, and a ridge calls it `card`.**
        #
        # `bar` labels arrive as `label`, a ridge's arrive as `card`, a slope's as
        # `event` — three names for one thing, which is the form's own vocabulary and
        # documented in SCHEMA. Reading only `label` charged the sixth subject's ridge
        # with 「这一行没有标签」 on two rows that printed 「学徒 / 第一年 / 0 芬尼」 in full:
        # the criterion was looking for the wrong key, not the page for its wording.
        #
        # The fallbacks are ordered by how specific they are, and the registry below is
        # the *same* set `_label_text_of` uses, so a page cannot pass one check and fail
        # the other by choosing a form.
        text = str(label.get('label') or label.get('card') or label.get('event')
                   or '').strip()
        if not text:
            findings.append({
                'code': 'figure-unmeasured-unstated', 'severity': 'blocker',
                'diagnostic': 'figure-mark-absent-unlabelled',
                'path': f'{path}.markAbsent["{slot}"]', 'node': node,
                'slot': slot, 'state': state,
                'message': (f'{path}: 第 {slot + 1} 个标记（节点 {node or "?"}）声明了 '
                            f'markAbsent「{state}」，但这一行没有标签 —— '
                            '读者看到的是一根画不出来的条，不知道自己该读"0"还是读'
                            '"没有这一项"。给这一行一个 label，写明它是哪一种'),
            })
    return findings


def check_absent_legend(drawn_states, page_text: str, page_label: str = '') -> list[dict]:
    """A page that draws the notation owns the reader a key to it (R18 §2 ruling 5).

    **The defect this closes is not a wrong mark, it is an unexplained one.** R17 gave the
    four states four shapes and one obligation — the row's own label must say which zero it
    is — and stopped there. So the sixth subject's p09 printed 「漂洗工 / 不适用 / 账簿无章程」
    beside a dash at the baseline, and a reader who had not seen the other pages had no way
    to know that a dash means *this question does not apply* rather than *nothing measured*.
    The states exist to be distinguishable; a mark nobody can decode is decoration.

    **Read from the page, not from the declaration.** ``page_text`` is everything a reader
    can see, and the test is that every state's own word appears in it — 「● 测得为零」 and its
    three siblings. A page that declares `markAbsent` and prints a key the audit cannot find
    is a page whose key is in a comment, which is the same failure one level out.

    **All four words, not the one or two a page happens to draw.** A page-local key means the
    notation has to be re-learned on every page that uses it, and the two abstaining states
    are exactly the ones a reader guesses wrong. Four words are under forty characters on one
    line, which is the whole argument for doing it once per page.

    Severity is **major**, and the argument is the one FIRST-PAGE §12 makes for the state
    itself: a zero-width mark whose meaning the reader supplies is an encoding that lies by
    omission. The difference between ● and ⌀ is the difference between 「测了，是 0」 and
    「这一项在这里不适用」 — opposite claims drawn identically. `figure-encoding-undeclared`
    already charges the *undeclared* case at blocker; this charges the *undecodable* one.

    No new code: the missing-key case reuses `figure-encoding-undeclared` (the code for "a
    mark whose meaning is not written down") and carries the diagnostic name
    ``figure-mark-absent-legend`` so a self-check and the evidence board can count this
    device without the frozen code count moving. R14–R17 set that precedent three times.
    """
    states = sorted({str(state or '') for state in (drawn_states or ())})
    states = [state for state in states if state in MARK_ABSENT_STATES]
    if not states:
        return []
    flat = str(page_text or '')
    missing = []
    for state in MARK_ABSENT_KEY_STATES:
        glyph, word = MARK_ABSENT_WORDS[state]
        if word in flat:
            continue
        missing.append(f'{glyph} {word}')
    if not missing:
        return []
    drawn = '、'.join(f'{MARK_ABSENT_WORDS[state][0]} {state}' for state in states)
    return [{
        'code': 'figure-encoding-undeclared', 'severity': 'major',
        'diagnostic': 'figure-mark-absent-legend',
        'page': page_label, 'states': states, 'missing': missing,
        'message': (
            f'这一页画了 {drawn} 的记号，但页面上没有解释这套记号的图例 —— '
            f'缺 {("/".join(missing))}。'
            '零宽标记的四种状态是四种相反的断言（测了是 0 / 还没有 / 查无记录 / 不适用），'
            '画出来却只差一个符号；读者没被告知哪个符号是哪个意思，就只能自己猜，'
            '而「测了，是 0」和「这一项不适用」猜反了，结论就反了。'
            '在页面上印出这四个词：● 测得为零　○ 尚无数据　⌀ 查无记录　— 不适用。'),
    }]


def _number_printed(value: float, printed: str) -> bool:
    """Does this interval end appear as type on the page?

    The comparison is numeric, not textual, because the same quantity is set in more
    than one legal way: ``-2``, ``−2``, ``-2.0``, ``−2%`` and ``−2 – +2 %`` all state
    the end, and demanding one spelling would make the criterion a house style.

    The **sign is part of the number**, which is why this cannot reuse
    ``content.numbers_in``: that regex matches magnitudes, and an interval straddling
    zero prints −2 and +2, so a magnitude-only read would accept either sign for
    either end and pass an interval that says the wrong thing. Signs are normalised
    across the three hyphens a deck may contain — ASCII, U+2212 minus, and the
    full-width one — and then compared with a 0.05 tolerance, which is far tighter
    than the spacing between any two ends a page would declare.
    """
    target = float(value)
    for match in _SIGNED_NUMBER.findall(str(printed or '')):
        try:
            found = float(match.replace('−', '-').replace('－', '-')
                          .replace('＋', '+'))
        except ValueError:
            continue
        if abs(found - target) <= 0.05:
            return True
    return False


# A number as a page sets it: an optional sign (ASCII, U+2212, full-width), digits with
# an optional decimal part. Thousands separators are not folded here — a page that
# prints 5,000 is stating five thousand, and the ends of these intervals are short
# decimals, so the extra branch would only add ways to be wrong.
_SIGNED_NUMBER = re.compile(r'[+\-−－＋]?\d+(?:\.\d+)?')


def _slot_nodes(proposal: 'Proposal') -> list[str]:
    """The node id behind each mark slot, matching ``figrender._slot_index``.

    Duplicated deliberately in spirit, not in code: ``figrender`` needs it to stamp
    ``nodeId`` on layers, this module needs it to name a slot in a finding before any
    layer exists. Both read the same three declarations (``group``, a list of reads,
    plain ``nodes``) so they cannot disagree about which node a slot is.
    """
    groups = proposal.raw.get('group')
    if isinstance(groups, list) and groups:
        out = []
        for group in groups:
            members = [str(item) for item in group] if isinstance(group, list) else []
            out.append(members[0] if members else '')
        return out
    reads = proposal.args.get('n')
    nodes = list(proposal.nodes)
    if isinstance(reads, list) and nodes:
        return [nodes[min(index, len(nodes) - 1)] for index in range(len(reads))]
    return nodes
