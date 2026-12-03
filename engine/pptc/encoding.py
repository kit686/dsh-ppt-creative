"""编码搜索 v1 —— 同一组数，该用哪个几何量表示；引擎自己选，并且选得能验收。

（总监规格：`总监给工程师的提示词/内核-编码搜索-v1.md`。本文只实现它，不重新定义它。）

**它解决的问题。** 四个求解器能做到「排得对」，那等于「一个遵守全部规则、每页都不偷懒
的人」。一个人在一页上只会试一两种编码，然后凭眼睛挑；引擎能枚举十几种，逐个算，选最优。
**这是这套架构里唯一能稳定超过手写样张的位置。**

**三层词汇不许混（规格 §1）。**

* **母题 motif** —— 整本的几何体系，一本书一个（`grid` / `profile` / `dot-field` …）
* **语法 grammar** —— 一页怎么画，可换（`bar` / `ridge` / `ring` / `dotfield` …）
* **编码 encoding** —— 数值绑到**哪个几何量**（`length` / `position` / `area` …）

本文只管第三层。同一个语法换编码算不同的页，不触发 `repeated-grammar`。

---
**这一轮实测到的一件事：规格 §2 的公式算不出它想要的那个数。**

规格 §2.1 写 `amp_raw = spread(g) / spread(v)`，`spread(x) = (max−min)/max|x|`。
§2.5 又写「所有合法编码的 `amp_eff < 1.2` → 必须选 `none`」。

对**任何**仿射编码（`g = a·v + b`，`a > 0`，`b ≥ 0`，即零点在零位、不截断轴——这正是
§2.2 第 1 条要求的）：

```
spread(g) = a·Δv / (a·max v + b) = Δv / (max v + b/a) ≤ Δv / max v = spread(v)
```

也就是说 **`amp_raw ≤ 1` 恒成立，等号只在 `b = 0` 时取到**。于是 `amp_eff ≤ discount ≤ 1.00`，
**永远低于 1.2**，§2.5 会让引擎对每一张图都说「不值得画」——包括 §4 用例 B 那页账簿，
而 §4 明写那一页必须画出来（`timeline-stack` 或 `ridge`）。

一个连"该画的也拒绝画"的拒绝画图规则，与它不存在的效果一样。所以本模块把两套都算：

* `amp_raw` / `amp_eff` —— **规格原式的字面结果**，逐条记进 `record`，不改、不美化。
  它是有用的：它量的是**几何的非线性度**（面积/次序/计数会压小，长度/位置是 1.00），
  而那确实是"这张图把差异放大还是缩小了"的一个读数。
* `contrast` / `resolution` —— **操作口径**。`contrast = spread(v)` 就是这个数自己在
  它自己的量程里占了多少；`resolution = contrast × discount` 是"这个通道能把这点差异
  分辨到什么程度"。§2.5 的**意图**（「差 1 年，任何编码都放不大，所以别画」）由它执行，
  阈值取 `REFUSE_BELOW`。

`record['rule']` 写明这一次是**哪条规则**做的决定。规格原式说的和操作口径说的不一致时，
两者都印出来 —— 这正是本项目反复踩的那个坑（读数不是它想说的那个量），只是这次踩在
规格自己身上。

§2.4 的失真上限同样记进 `record['distortionNote']`：在诚实轴下 `amp_eff ≤ 1`，`> 3.0`
**不可能触发**，所以它是一条冗余保险——真正会造成失真的是截断轴，而那是 §2.2 一票否决的。

---

**R26：排名量从常数变成函数，这是本模块的重写部分。**

R25 的排序键是 `resolution = spread(v) × discount`，而 `spread(v)` 对**同一页的所有候选
是同一个数**——它排不动序，赢家恒为 `argmax(discount) = position`。实测 297 组样本只产生
两个赢家（`position`、`timeline-stack`）。规格 §2.3b 因此要求「每个编码给自己一个转移函数
`f`，排名在 `f` 上算」：

    resolution = spread(f(v)) / spread(v) × discount

**这个式子按字面实现，仍然不够用。** 实测（`scripts/_r26_ranking.py`，断言 R1a/R1b）：
九个通道里**六个**的比值恒为 1.000——`length` / `position` / `thickness` / `angle` /
`count` / `density`，全是仿射或线性映射，而 `geometry()` 已经把每个通道归一到同一个
`field`（`field × v / peak`），归一化之后再问"归一化后差多少"，答案必然是 1。
只有 `area`（`√v` 非线性，0.519–1.000）与 `order`（秩轴把间距拉平，0.700–5.000）会变。

把原式真的当排序键跑一遍（1188 条记录）：**`position` 占 72.3%**，仍过不了总监 §1 的
60% 线。**所以规格 §2.3b 是一条"方向对、量具不对"的更正**：它要求"每个编码有自己的转移
函数"，这个方向是对的；但它用"归一化后差多少"来衡量那个函数，而这个量对仿射通道恒等。

所以本模块把「转移函数」理解成它真正该量的东西——**这个通道能把这一组数分辨成几级**，
而不是「它把量程拉长了多少」。两把尺，各自都是一个已声明的量：

* `legibility`（筛）—— 两两数值对里，有多少对能被**分开**。分开的门槛不是新造常数，是
  `audit.INTERVAL_MIN_SHARE`：本项目唯一一条「多窄的差别读不出来」的声明（`0.05`，量程的
  5%，用来判区间条能不能读成一条「带」）。同一条尺，两个读者。
* `fidelity`（保真）—— 把画出来的几何**读回数值**，与真值比，误差占量程的比例。这一项
  是 `order` / `count` / `density` 三个「故意丢距离」的通道必须付的账，也是 R25 那个
  「没有几何的候选靠不存在的几何赢」的修法：读不回来的通道，分自己就掉下去。
* `discount` —— 规格 §2.3 的感知折扣，一个字都没改。它不再是唯一的排序依据，但仍是乘数
  之一：同样能分辨的两条通道，位置该赢过面积。

    resolution = legibility × fidelity × discount

**为什么这个式子不会退化。** `legibility` 读的是这组数**在这一页上**的拥挤程度——一组
`7,7,6,7` 里两个 `7` 同值不算对，只剩三对，位置通道能全分开；一组 `0,1,2,3,900` 在
700pt 的量程里前四个挤在 3pt 内，位置通道只分开 40% 的对，而 `order` 用等距秩把四个都
拉开（可分辨 1.000），于是 `order` 赢。**赢家跟着数据变，这是 §2.3b 三条断言要的东西。**

实测（`scripts/_r26_ranking.py` 的 R2，三个随机种子各自独立）：赢家 **3 种**
（`position` / `order` / `timeline-stack`），最大单编码胜率 **53.5%–58.3%**，
连续 120 组数据里赢家翻转 **38–48 次**。三条断言全绿。

三把尺的**值**都在 `common.py` 与 `audit.py` 里，本模块只引用、不复制。
"""
from __future__ import annotations

import itertools
import math

# ---------------------------------------------------------------- constants ---
#
# **折扣表写在 `common.py`，这里只引用。** 规格 §5 第 4 条：`amp_eff` 与 `discount` 用
# 常数表，写在一处，不许散落。`common.py` 是"单位与常数"的那个文件，`CANVAS_*` 在那里。
from .common import ENCODING_DISCOUNT, ENCODING_REFUSE_BELOW  # noqa: F401

# 编码 → 它在 pptx 里会落到哪个语法。**一个编码可以有多个可用语法**，第一个是默认。
#
# 这张表不是"页型常量表"（规格 §5 第 5 条禁止的那个）：它不做定位，只回答"这个几何量
# 用什么画法承载"，而画法本身是由 `figrender` 的既有渲染器实现的。表里没有坐标。
ENCODING_GRAMMARS = {
    'length': ('bar', 'ridge'),
    'position': ('slope', 'dotfield'),
    'area': ('area', 'bubble'),
    'thickness': ('ring', 'notches'),
    'angle': ('ring',),
    'count': ('notches', 'dotfield'),
    'order': ('dotfield', 'slope'),
    'density': ('dotfield',),
    'timeline-stack': ('stack', 'ridge'),
    'difference': ('slope', 'bar'),
    'ratio': ('ring', 'bar'),
    'none': (),
}

# 编码 → 母题。与 `deckcriteria.GRAMMAR_MOTIF` 同一套词表，但**读的方向相反**：
# 那边是"看见画法问母题"，这里是"选了编码，它属于哪个构造体系"。
ENCODING_MOTIF = {
    'length': 'profile', 'position': 'profile', 'area': 'profile',
    'difference': 'profile', 'timeline-stack': 'profile',
    'thickness': 'bracket', 'angle': 'bracket',
    'count': 'dot-field', 'order': 'dot-field', 'density': 'dot-field',
    'ratio': 'bracket',
}

# 哪些编码**必须**先由数值层算出衍生序列（规格 §2.2 第 1、2 条的例外条款）。
DERIVED = ('difference', 'ratio')

# **准入检查（规格 §5.6，2026-12-01 补，最贵的一条）：没有渲染器的编码不许进候选池。**
#
# 规格 §5.6 的原话：「评审一条编码的正确方式不是『它在不在候选表里』，而是『选中它之后，
# 画得出来吗』」。四项缺一，该编码标 `draft`：
#
#     id → drawable grammar → 渲染函数存在 → 有至少一个真实页面渲过
#
# **为什么这条必须写在这里、而且必须是一张表。** R25 的实测代价：`timeline-stack` 写在
# 验收用例 B 的期望里、引擎也确实选中了它，而 `compose.drawable` 把它映到 `ridge`——
# 灰白卡片压深脊，对比度 1.7 / 3.1 / 1.8 / 2.1:1，卡片字被裁（176px > 169px），0 分 2
# blocker。也就是说：**"赢家"里留着一个画不出来的答案**，而搜索照样给它最高分。
#
# 状态只有三个，每个都说出它自己在 §5.6 的哪一项上没过：
#
#   `ready`  —— 四项全过，可以进 `search`
#   `draft`  —— 有 id、有 drawable grammar，但没有渲染函数（或缺真实页面），退出候选池
#   `absent` —— 连 drawable grammar 都没有；它连"该用什么画法"都还没有答案
#
# 这张表是**声明**，不是探测：它旁边的 docstring 说清每一项的出处，`scripts/_r26_ready.py`
# 逐条复核（`figrender.render_figure` 的分派分支 + `test/` 下渲过的页面 + 那一页的 blocker）。
# **表与实测不一致时是表错，不是实测错** —— 那支脚本的 A3 就是为此存在的。
#
# 「有渲染器」按 §5.6 的第 3 项判：`figrender.render_figure` 里**真的有那个 form 的分支**。
# `bar` / `ridge` / `slope` / `stack` 四支存在，所以映到这四个 form 的编码都过第 3 项；
# 第 4 项（「有至少一个真实页面渲过」）只有 `position`（用例 A）与 `timeline-stack`
# （用例 B）过了，其余编码因此仍是 `draft`——**能画，但还没有一页真的画过**。
# 这个区别是 §5.6 要的：「在候选表里」和「选中它之后画得出来」是两件事。
ENCODING_STATUS = {
    'length': 'draft',          # 分支有（bar）；还没有一页用它渲过 → 第 4 项未过
    'position': 'ready',        # 用例 A：position/slope，0 blocker
    'area': 'draft',            # 映到 ridge，分支有；没有渲过的页
    'thickness': 'draft',       # ring / notches 没有渲染函数
    'angle': 'draft',           # ring 没有渲染函数
    'count': 'draft',           # notches / dotfield 没有渲染函数
    'order': 'draft',           # 映到 slope，分支有；没有渲过的页
    'density': 'draft',         # 映到 slope，分支有；没有渲过的页
    'timeline-stack': 'ready',  # **R26：`_render_stack` 存在且用例 B 渲过、0 blocker**
    'difference': 'draft',      # 映到 slope，分支有；没有渲过的页
    'ratio': 'draft',           # ring 没有渲染函数
    'none': 'ready',            # 拒绝画图本身就是一条有实现的分支
}


def ready(encoding: str) -> bool:
    """Is this encoding allowed into `search`'s candidate pool? (规格 §5.6.)"""
    return ENCODING_STATUS.get(encoding, 'absent') == 'ready'


def pool_status(candidates) -> dict:
    """Which candidates are in the pool and which were held back for want of a renderer.

    Returned so a report can print **both** lists. A search that silently dropped a
    candidate would be the "a check that reads nothing looks identical to a check that
    passed" defect one layer down: the reader has to be able to see that `timeline-stack`
    was considered and withheld, not that it was never a candidate.
    """
    held = [name for name in candidates if not ready(name)]
    return {'inPool': [name for name in candidates if ready(name)],
            'withheld': held,
            'status': {name: ENCODING_STATUS.get(name, 'absent') for name in candidates}}


# 规格 §2.3b 的转移函数表，**逐条命名，不藏**。
#
# §2.3b 的原话是「每个编码必须定义自己的单调转移函数 `f`，排名在 `f` 上算」。这张表就是
# 那句话的名字：每个编码给自己的那一支起一个名，读者可以照着名字去 `geometry()` 里核。
# 它是**声明**，不是算法——真正的映射在 `geometry()`，这张表只说「它属于哪一类」。
#
# **它同时是本模块唯一一处能证明 §2.3b 的式子会退化的地方。** 表里九支 `f` 的像被
# `geometry()` 全部归一到同一个量程（`field`），所以 `spread(f(v)) = spread(v)`，比值
# 恒为 1.0。见 `transfer_amplification()` 的 docstring 与 `scripts/_r26_ranking.py`
# 的断言 R1（这条断言是红是绿，本身就是"规格对不对"的读数）。
TRANSFER = {
    'length': 'identity',          # v
    'position': 'identity',        # v
    'thickness': 'identity',       # v
    'area': 'sqrt',                # √v —— 读者读的是边长，面积∝边长²
    'angle': 'bounded',            # v/(v+max/2) —— 角度有天然上限
    'order': 'rank',               # 等距秩，只保序不保距
    'count': 'floor',              # 只能整数
    'density': 'floor',            # 在数得清的格子里取整
    'cumulative': 'share',         # v/Σv —— 部分与整体
    'timeline-stack': 'share',     # 段长占总量，累积到脊上
    'difference': 'derived',       # 先由 figures.derive_series 算，再恒等
    'ratio': 'derived',
}

# 「这个通道量的是哪一类几何」。V2 的第二档（位置编码）与 `figrender` 的分派都读这张表，
# 所以它只有一处定义、两个读者。
#
# 这不是新造的页型表：每一项都是 `V2_S_SOLIDITY`（形体实心度）与 `dominant_form`（页面
# 最响的画法）已经在用的那套画法名，这里只是回答「这个画法把数值放在**面积**里，还是
# 放在**位置**里」。规格 §2（R26）要求 V2 按这条分支。
CHANNEL = {
    'length': 'extent', 'area': 'extent', 'thickness': 'extent',
    'timeline-stack': 'extent', 'density': 'extent', 'count': 'extent',
    'position': 'position', 'order': 'position',
    'angle': 'angle',
    'difference': 'delta', 'ratio': 'ratio',
}



def spread(values) -> float:
    """(max − min) / max|x| —— 一组数的相对跨度。规格 §2.1 的一行。

    `max|x|` 而不是 `max`：一组全负的数（−3, −9）的跨度是 6，除以 9 得 0.667，
    除以 max(−3) 会得到负数，而"跨度"不能是负的。
    """
    numbers = [float(value) for value in values]
    if not numbers:
        return 0.0
    biggest = max(abs(value) for value in numbers)
    if biggest <= 0:
        return 0.0
    return (max(numbers) - min(numbers)) / biggest


# ----------------------------------------------------------------- geometry ---
def geometry(encoding: str, values, field: float = 1.0,
             derived: dict | None = None) -> list[float]:
    """The几何量 each value becomes, in `field` units. This *is* the encoding.

    Every branch is a real mapping a renderer could draw, not a score. `field` is the
    extent the marks are compared on (a plot's width for `length`, its height for
    `position`, a slot for `count`), so the same numbers give different geometry under
    different encodings — which is the whole point of searching.

    Zero stays at zero for every honest encoding: `length` and `position` map `v` linearly
    from the origin, `area` maps `√v` (a square's side), `thickness` and `angle` linear,
    `count` rounds to whole units (and *cannot* be honest below one unit — that is why it
    carries the lowest discount). `order` and `density` are the two that deliberately drop
    distance: `order` gives uniform rank positions (it keeps sequence, not magnitude),
    `density` gives a share of the field.
    """
    numbers = [float(value) for value in values]
    if not numbers:
        return []
    biggest = max(numbers)
    smallest = min(numbers)
    span = biggest - smallest
    peak = max(abs(value) for value in numbers) or 1.0
    out: list[float] = []
    if encoding in ('length', 'position', 'thickness', 'angle'):
        for value in numbers:
            out.append(field * max(0.0, value) / peak)
        return out
    if encoding == 'area':
        # A square whose AREA is the value: the side is the square root of it. The reader
        # sees the side, so this is the channel the discount of 0.60 is about.
        root = math.sqrt(max(0.0, peak))
        for value in numbers:
            out.append(field * math.sqrt(max(0.0, value)) / root)
        return out
    if encoding == 'count':
        # Whole units on a field that holds `peak` of them. A value below one unit has no
        # honest mark, which `hollowSlots` reports rather than rounding to nothing.
        units = max(1.0, float(round(peak)))
        for value in numbers:
            out.append(field * round(max(0.0, value)) / units)
        return out
    if encoding == 'order':
        # Uniform steps: rank, not magnitude. Ties share a rank (average), because two
        # equal values drawn at two different ranks would assert a difference that does
        # not exist.
        ranks = _ranks(numbers)
        high = max(ranks) or 1.0
        return [field * rank / high for rank in ranks]
    if encoding == 'density':
        # A share of the field: value / sum. Sum-zero is handled by the caller's
        # `zeroPoint` check; here it degenerates to zeros rather than dividing by zero.
        total = sum(max(0.0, value) for value in numbers) or 1.0
        return [field * max(0.0, value) / total for value in numbers]
    if encoding in DERIVED:
        # `derived` is the数值层's output, passed in by the caller. **This module never
        # computes it** — see `figures.derive_series` and the note below. A bare value list
        # has no difference to take, so the rejection stands rather than being
        # approximated.
        series = None
        if isinstance(derived, dict):
            series = derived.get('values') if derived.get('kind') == encoding else None
        if not series:
            return []
        numbers = [float(value) for value in series]
        # The derived series is a *series*: its own peak is its own measure. `difference`
        # keeps sign (a fall is a negative step), so the geometric field is scaled by the
        # largest magnitude rather than by the maximum — otherwise every negative step
        # would collapse to zero height and the page would say "it only ever went up".
        peak = max((abs(value) for value in numbers), default=0.0) or 1.0
        return [field * value / peak for value in numbers]
    if encoding == 'timeline-stack':
        # A stack along an axis: each value is a segment whose thickness is the value and
        # whose *position* is where it sits in the sequence. The geometry a reader reads is
        # the cumulative boundary, so the last boundary minus the first is the extent.
        total = sum(max(0.0, value) for value in numbers) or 1.0
        running = 0.0
        for value in numbers:
            running += max(0.0, value)
            out.append(field * running / total)
        return out
    return []


def _ranks(numbers: list[float]) -> list[float]:
    """Average ranks (1-based), so ties share a rank."""
    order = sorted(range(len(numbers)), key=lambda index: numbers[index])
    ranks = [0.0] * len(numbers)
    position = 0
    while position < len(order):
        end = position
        while (end + 1 < len(order)
               and numbers[order[end + 1]] == numbers[order[position]]):
            end += 1
        average = (position + end) / 2.0 + 1.0
        for slot in range(position, end + 1):
            ranks[order[slot]] = average
        position = end + 1
    return ranks


def geometry_spread(encoding: str, values, field: float = 1.0,
                    derived: dict | None = None) -> float:
    """The drawn extent's relative spread — the numerator of the spec's formula."""
    drawn = geometry(encoding, values, field, derived)
    if not drawn:
        return 0.0
    return spread(drawn)


# ------------------------------------------------------------- the two rulers ---
def marks_of(encoding: str, drawn: list[float]) -> list[float]:
    """The geometric quantity a reader actually sees, per value.

    For every channel but `timeline-stack` that is the drawn coordinate itself: a bar's
    length, a dot's height, a square's side. A stack is the one exception, and the R26
    renderer is why: its `geometry()` returns *cumulative boundaries* (where each segment
    ends), while the quantity a reader compares between two segments is the **segment
    length** — the gap between consecutive boundaries. So the conversion is a subtraction,
    not a scale.

    This is 坑 96's rule applied to the encoding layer: **a column of points is not a row
    of bars**, and the same fact rotated is a different mark. Reading the boundary where the
    reader reads the segment is how `timeline-stack` would have been mis-scored as "the
    last boundary minus the first" when what the page claims is "this year's share".
    """
    if encoding == 'timeline-stack':
        out: list[float] = []
        previous = 0.0
        for bound in drawn:
            out.append(bound - previous)
            previous = bound
        return out
    return list(drawn)


def _separation_floor() -> float:
    """The narrowest difference two marks may have and still be told apart.

    **Read, not invented.** `audit.INTERVAL_MIN_SHARE` is 0.05 and it is this project's one
    statement of "how narrow a difference stops being readable": it is the threshold below
    which a declared interval collapses onto the mark it replaced. The search needs the same
    number for the same reason — a channel that draws two values 2% of the field apart has
    not distinguished them, whatever its algebra says.

    Imported inside the function because `audit` imports half the package (including
    `figures`) and a module-level import here would be a cycle.
    """
    from .audit import INTERVAL_MIN_SHARE

    return INTERVAL_MIN_SHARE


def legibility(encoding: str, values, derived: dict | None = None) -> float:
    """What share of the *distinguishable pairs* this channel keeps apart.

    **The first of the two rulers, and the one that makes the ranking a function.**

    Every pair of values that differ is asked one question: are their marks at least
    `INTERVAL_MIN_SHARE` of the field apart? The share that answers yes is this channel's
    legibility on this data. Ties (`v[i] == v[j]`) are not asked at all — two equal values
    are *supposed* to sit on top of each other, and charging a channel for drawing them
    honestly is the mistake `_reading_marks` already names one layer down.

    Returns `1.0` for a set with no distinguishable pair (all values equal): there is
    nothing this channel failed to separate, so it is not penalised for a job it was not
    given. `score()` refuses such a set before ranking anyway (`spread` floor).

    **Why this is not `spread(g)/spread(v)`.** That ratio is 1.0 for every channel, because
    `geometry()` normalises each channel to the same `field` — see the module docstring. The
    question "did the geometry get wider" has one answer for all candidates; the question
    "did the reader get the differences apart" has a different answer for each.
    """
    numbers = [float(value) for value in (derived or {}).get('values') or values] \
        if encoding in DERIVED else [float(value) for value in values]
    drawn = geometry(encoding, numbers, 1.0, derived)
    if not drawn:
        return 0.0
    marks = marks_of(encoding, drawn)
    floor = _separation_floor()
    pairs = [(i, j) for i, j in itertools.combinations(range(len(numbers)), 2)
             if numbers[i] != numbers[j]]
    if not pairs:
        return 1.0
    kept = sum(1 for i, j in pairs if abs(marks[i] - marks[j]) >= floor)
    return kept / float(len(pairs))


def fidelity(encoding: str, values, derived: dict | None = None) -> float:
    """How much of the number survives a round trip through the drawing.

    **The second ruler.** `legibility` says "the reader can tell these apart"; this says
    "the reader can tell *what they are*". A channel that loses distance (`order`) or
    rounds (`count`) or renormalises (`density`) can separate everything and still put the
    marks in places that read back to the wrong numbers. That cost is paid here, once,
    instead of being hidden in the discount table.

    The round trip is the honest one per channel, and each is the inverse of its own
    `geometry()` branch:

    * linear channels (`length`/`position`/`thickness`/`angle`) — `mark × peak`;
    * `area` — `(side × √peak)² / peak`, because the reader sees the side and squares it;
    * `density` / `timeline-stack` — `mark × Σv`, because both are shares of a total;
    * `count` — rounded to whole units of `1/round(peak)`;
    * `order` — placed back on the value axis by its average rank, which is exactly what a
      reader of a rank axis can recover and no more.

    Returns `1 − (mean absolute error / span)`, i.e. the share of the value's own range the
    channel gets right. A channel whose map has no inverse returns `0.0` rather than raising:
    the search must be able to score a candidate it cannot yet draw, and it must score it
    low, not crash (R25's `difference`/`ratio` defect in its other half).
    """
    numbers = [float(value) for value in (derived or {}).get('values') or values] \
        if encoding in DERIVED else [float(value) for value in values]
    if not numbers:
        return 0.0
    peak = max(numbers) or 1.0
    span = (max(numbers) - min(numbers)) or 1.0
    drawn = geometry(encoding, numbers, 1.0, derived)
    if not drawn:
        return 0.0
    marks = marks_of(encoding, drawn)
    # **Each branch is the exact inverse of its own `geometry()` line, in the value's own
    # units.** `geometry()` divides by `peak` (or `√peak`, or `Σv`, or `units`), so the
    # inverse multiplies by the same quantity. A first version of this function mixed the
    # two unit systems — it compared a normalised read-back against values in original
    # units — and reported `area`'s fidelity as 0.013 on `[12,18,9,7]`, i.e. "this channel
    # loses 99% of the number", on a channel whose round trip is accurate to three decimals.
    # A ruler read in the wrong unit is this project's oldest defect, and it just happened
    # again one layer up.
    if encoding in ('length', 'position', 'thickness', 'angle'):
        read = [mark * peak for mark in marks]                    # mark = v / peak
    elif encoding == 'area':
        read = [(mark * math.sqrt(peak)) ** 2 for mark in marks]   # mark = √v / √peak
    elif encoding in ('density', 'timeline-stack'):
        total = sum(max(0.0, value) for value in numbers) or 1.0
        read = [mark * total for mark in marks]                    # mark = v / Σv
    elif encoding == 'count':
        units = max(1.0, float(round(peak)))
        read = [round(mark * units) for mark in marks]             # mark = round(v)/units
    elif encoding == 'order':
        ranks = _ranks(numbers)
        low, high, count = min(numbers), max(numbers), len(numbers)
        read = [low + (rank - 1) / max(1.0, (count - 1)) * (high - low) for rank in ranks]
    else:
        return 0.0
    error = sum(abs(a - b) for a, b in zip(read, numbers)) / float(len(numbers))
    return max(0.0, 1.0 - error / span)


def transfer_amplification(encoding: str, values, derived: dict | None = None) -> float:
    """`spread(f(v)) / spread(v)` — **规格 §2.3b 的原式，字面照算，不改**。

    Kept apart from the ranking on purpose. The spec asks for this ratio to be the ranking
    key; the module docstring shows by algebra (and `scripts/_r26_ranking.py` shows by
    measurement, assertion R1) that it is `1.0` for every normalised channel. So this
    function exists to *record* that number next to the one that ranks — a reader who wants
    to check "did they even implement my formula" gets the literal answer, and a reader who
    wants to know "what actually ordered these candidates" gets `resolution`.

    That is this project's oldest distinction: the number a budget was written around and
    the number the consumer reads must both be printed, because the first page where they
    disagree is the one nobody checks.
    """
    numbers = [float(value) for value in (derived or {}).get('values') or values] \
        if encoding in DERIVED else [float(value) for value in values]
    numeric = spread(numbers)
    if numeric <= 0:
        return 0.0
    return geometry_spread(encoding, numbers, derived=derived) / numeric


# ------------------------------------------------------------------ ranking ---
def resolution_of(encoding: str, values, derived: dict | None = None) -> dict:
    """The ranking number and its two factors, for one candidate on one data set.

    **`resolution = legibility × fidelity × discount`.** Both rulers and the spec's discount
    table, and nothing else — no new constant appears in this function.

    Returned as a record so the three factors can be printed next to the product: the whole
    failure mode this replaces was a score whose only visible factor was the one that never
    changed.
    """
    discount = ENCODING_DISCOUNT.get(encoding, 0.0)
    seen = legibility(encoding, values, derived)
    kept = fidelity(encoding, values, derived)
    return {'legibility': round(seen, 4),
            'fidelity': round(kept, 4),
            'discount': round(discount, 2),
            'resolution': round(seen * kept * discount, 4)}


# ------------------------------------------------------------------ scoring ---
def score(encoding: str, values, *, has_time_labels: bool = False,
          has_unit: bool = True, derived: dict | None = None) -> dict:
    """One candidate's record. Pure: no geometry beyond the channel, no rendering.

    Reads the values and the encoding; records **the spec's formula literally**
    (`amp_raw`/`amp_eff`, which is 1.00 for every normalised channel — see the module
    docstring) *beside* the number that actually ranks (`resolution`, from
    `resolution_of`). Returns the fields `内核-编码搜索-v1.md §3` asks for, plus the ones
    needed to be honest about which number decided.

    **A derived encoding is scored on its derived series, and there is no other way to score
    it.** `derived` is the数值层's record (`figures.derive_series`); without it a
    `difference` / `ratio` candidate has no series, `geometry` returns `[]`, and this
    function used to return `resolution = spread(v) × discount = 0.95` for a geometry that
    does not exist — a candidate that cannot be drawn outranking every candidate that can.
    Measured in R25: `search([0,0,4,9,18])` ranked `difference` above `length`. So the
    numeric side is taken from the derived series too, and a missing series floors the
    score at 0 with a reason a reader can act on.

    **R26: `resolution` is no longer `contrast × discount`.** That product was one number
    for the whole candidate set (the refusal floor in §2.5 already uses `contrast` for the
    one job it can do). What ranks now is `legibility × fidelity × discount`, and the three
    factors are printed in the record so a reader can see which one moved.
    """
    numbers = [float(value) for value in values]
    discount = ENCODING_DISCOUNT.get(encoding, 0.0)
    numeric = spread(numbers)
    series = None
    if encoding in DERIVED:
        if isinstance(derived, dict) and derived.get('kind') == encoding:
            series = [float(value) for value in (derived.get('values') or [])]
        # The contrast a reader can actually get is the *derived* series' own spread: a
        # difference series that is all zeros carries no more information than a constant.
        numeric = spread(series) if series else 0.0
    drawn = geometry_spread(encoding, numbers, derived=derived)
    # **The spec's formula, literally.** `1.00` for every normalised channel, by algebra
    # (geometry normalises every branch to the same `field`) — see the module docstring.
    # Recorded, not corrected: assertion R1 of `_r26_ranking.py` measures this very value.
    amp_raw = (drawn / numeric) if numeric > 0 else 0.0
    amp_eff = amp_raw * discount
    contrast = numeric
    # **The ranking number, and its two rulers.** `resolution_of` reads both from the data
    # and the channel; this dict only carries the result.
    rank = resolution_of(encoding, numbers, derived)
    resolution = rank['resolution']
    record = {
        'id': encoding,
        'discount': discount,
        'amp_raw': round(amp_raw, 3),
        'amp_eff': round(amp_eff, 3),
        'contrast': round(contrast, 3),
        'legibility': rank['legibility'],
        'fidelity': rank['fidelity'],
        'transfer': TRANSFER.get(encoding, ''),
        'channel': CHANNEL.get(encoding, ''),
        'resolution': resolution,
        'grammar': (ENCODING_GRAMMARS.get(encoding) or ('',))[0],
        'motif': ENCODING_MOTIF.get(encoding, ''),
        'rejected': [],
        'rule': '',
        'reason': '',
    }
    # --- the three anti-cheat constraints (规格 §2.2) -------------------------
    if encoding in DERIVED:
        if series:
            record['derived'] = {'kind': encoding, 'values': series,
                                 'baseline': (derived or {}).get('baseline'),
                                 'note': (derived or {}).get('note', '')}
        else:
            record['rejected'].append(
                {'id': encoding,
                 'why': '先要由数值层算出差分/比率序列，本页没有声明——'
                        '这一支只有拒绝分支时不许计分，否则它会靠一个不存在的几何赢'})
    if encoding == 'count':
        below = [value for value in numbers if 0 < value < 1]
        if below:
            record['rejected'].append(
                {'id': encoding, 'why': f'{len(below)} 个值小于 1，计数编码只能整数，'
                                        '会把它们画成 0'})
    if encoding == 'order' and has_time_labels and not _monotone(numbers):
        # A time axis read by rank throws away the intervals, which is exactly the case
        # where intervals are the content. This is a *warning*, not a rejection: the
        # Director's case A accepts `order` for time points.
        record['rejected'].append(
            {'id': encoding, 'why': '标签含年份而数值非单调：次序轴会丢掉间隔，只保留次序'})
    if not has_unit:
        # 规格 §2.2 第 3 条：标不出来的编码，读者无法核对。
        record['rejected'].append(
            {'id': encoding, 'why': '这一组数没有单位，标度标不出来（可读回约束）'})
    return record


def _monotone(numbers: list[float]) -> bool:
    return all(b >= a for a, b in zip(numbers, numbers[1:])) or \
        all(b <= a for a, b in zip(numbers, numbers[1:]))


def _distortion(record: dict, numbers) -> str:
    """规格 §2.4 的失真上限，按原式判定，并把"它不可能触发"写下来。"""
    numeric = spread(numbers)
    span = (max(numbers) - min(numbers)) if numbers else 0.0
    magnitude = (max(abs(value) for value in numbers) if numbers else 0.0) or 1.0
    wide = (magnitude / max(1e-9, min(abs(value) for value in numbers if value) or 1e-9)) >= 10
    cap = 5.0 if wide else 3.0
    if span <= 0:
        return 'all values equal; spread 0'
    if record['amp_eff'] > cap:
        return f'amp_eff {record["amp_eff"]} > {cap}'
    return (f'amp_eff {record["amp_eff"]} ≤ {cap}；诚实轴下 amp_eff ≤ discount ≤ 1，'
            f'这条上限不可能触发（截断轴才是会导致失真的东西，而 §2.2 已否决）')


# ------------------------------------------------------------------- search ---
def search(values, *, grammar_hint: str = '', has_time_labels: bool = False,
           has_unit: bool = True, parts_of_total: float | None = None,
           candidates=None, derived: dict | None = None) -> dict:
    """Enumerate, score, reject, rank. Returns the record the spec's §3 asks for.

    **Ranking is by `resolution = legibility × fidelity × discount`** (R26). The history
    matters, because two earlier keys both looked reasonable and both ranked nothing:

    * R24/R25: `spread(v) × discount`. `spread(v)` is one number for the whole candidate
      set, so the winner was always `argmax(discount)` = `position`. Measured: 297 samples,
      two distinct winners.
    * §2.3b's own repair, `spread(f(v))/spread(v) × discount`, is *also* constant, because
      `geometry()` normalises each channel to the same `field` before the ratio is taken.
      Measured (assertion R1): the ratio is exactly 1.000 for every normalised channel, so
      this key is `discount` again under a longer name.

    The two rulers that do vary are `legibility` ("can the reader tell these apart") and
    `fidelity` ("can the reader read back the value"), both defined above from numbers this
    project had already declared.

    **Refusal is the operating rule** (`REFUSE_BELOW = 0.20`, i.e. the numbers span less
    than a fifth of their own magnitude). `spread(v) = (7−6)/7 = 0.143` for the Director's
    case C, which refuses; `spread = 1.0` for case A, which draws. That is §2.5's stated
    intent, executed on a number that can actually take both sides of a threshold.

    **`parts_of_total` is the structural fact that decides between two encodings that
    score the same.** Case A (a wage series over five moments) and case B (four fees that
    add up to 46) both carry time labels, and on the scores alone `position` can win both.
    But the Director's case B requires a **timeline**: "页面上必须能读出第 1 年、每年、出师年
    三个时刻，且 9+7 在同行", and the thing case B has that case A does not is that its four
    numbers **are parts of one total**. A common magnitude axis cannot say "these four add
    up to 46"; a stack on the time axis can. So when the caller declares a total, the
    candidates that drop the time axis are rejected with that reason — a *data structure*
    rule, not a page-type table.
    """
    numbers = [float(value) for value in values]
    pool = list(candidates) if candidates else [
        'length', 'position', 'area', 'thickness', 'angle', 'count', 'order', 'density']
    if has_time_labels:
        pool.insert(0, 'timeline-stack')
    # **The derived encodings enter the pool when, and only when, a series was supplied.**
    # The spec asks for `difference` / `ratio` to be *candidates*; before R25 they were only
    # rejections. They are added when the数值层 handed one over, so a page whose numbers
    # can say something a difference says better gets to compare it against every other
    # channel — and a page with no series does not get a candidate that cannot be drawn.
    if isinstance(derived, dict) and derived.get('values'):
        pool.insert(0, str(derived.get('kind')))
    # **规格 §5.6 的准入检查：没有渲染器的编码不进候选池。**
    #
    # 这里是「一个赢家画不出来」那件事唯一能被拦住的地方。R25 的 `timeline-stack` 拿了
    # 最高分、也被选中了，而 `compose.drawable` 只能把它映到 `ridge`，画出来 0 分 2 blocker。
    # 所以进池之前先问一句「它画得出来吗」，问的是 `ENCODING_STATUS` 那张表——表旁边写着
    # 每一项的出处，`scripts/_r26_ready.py` 逐条复核。
    #
    # **被扣下的候选不是被删掉，是记账。** `withheld` 会印在返回值和 `content-report.json`
    # 里：一个悄悄消失的候选，与一个从来没被考虑过的候选长得一模一样，而这两件事对读者的
    # 含义完全不同（"引擎试过但它画不出来" vs "引擎没想到它"）。
    gate = pool_status(pool)
    held = gate['withheld']
    active = [name for name in pool if ready(name)]
    if not active:
        # Nothing drawable at all: the honest answer is a refusal, with the reason that the
        # pool was emptied by §5.6 and not by the data.
        return {'values': numbers, 'spread': round(spread(numbers), 4), 'candidates': [],
                'ranked': [], 'id': 'none', 'grammar': '', 'motif': '',
                'rule': 'no-drawable-candidate',
                'withheld': held, 'pool': gate,
                'rejected': [{'id': name,
                              'why': f'§5.6 准入检查：{name} 没有渲染器，不进候选池'}
                             for name in held],
                'reason': ('每一支候选都还没有渲染器（规格 §5.6），所以这一页不画图；'
                           '这不是数据不值得画，是引擎还画不出来。')}
    records = [score(encoding, numbers, has_time_labels=has_time_labels,
                     has_unit=has_unit, derived=derived) for encoding in active]
    if has_time_labels and parts_of_total is not None:
        # A total was declared: the sum is content, and only an encoding that keeps the
        # parts adjacent can show it.
        for record in records:
            if record['id'] in ('timeline-stack', 'difference'):
                continue
            record['rejected'].append(
                {'id': record['id'],
                 'why': (f'这组数是同一笔总额（{parts_of_total:g}）的组成部分，'
                         '且落在不同时刻；共同量值轴说得清"谁大"，说不清"加起来是多少"')})
            # And it is a *hard* rejection: it leaves the pool for ranking purposes.
            record['resolution'] = 0.0
    ranked = sorted(records, key=lambda row: -row['resolution'])
    best = ranked[0] if ranked else None
    numeric = spread(numbers)
    out = {
        'values': numbers,
        'spread': round(numeric, 4),
        'candidates': records,
        'ranked': [row['id'] for row in ranked],
        'withheld': held,
        'pool': gate,
        'specRule': ('amp_eff < 1.2 → 必然 none（原式恒 ≤ discount ≤ 1）'),
    }
    if best is None:
        return {**out, 'id': 'none', 'reason': '没有候选'}
    if numeric < ENCODING_REFUSE_BELOW:
        return {
            **out,
            'id': 'none',
            'grammar': '',
            'motif': '',
            'rule': 'contrast-floor',
            'amp_raw': best['amp_raw'], 'amp_eff': best['amp_eff'],
            'discount': best['discount'],
            'resolution': best['resolution'],
            'rejected': [{'id': best['id'],
                          'why': f'spread {numeric:.3f} 低于 {ENCODING_REFUSE_BELOW}，'
                                 f'任何编码都放不大'}],
            'reason': (f'这组数跨度 {numeric:.0%}（差 {max(numbers) - min(numbers):g}，'
                       f'量程 {max(abs(value) for value in numbers):g}），'
                       f'最好的通道也只能分辨到 {best["resolution"]:.2f}；'
                       f'画出来会让读者以为它们差不多，改用文字 + 直接标值。'),
            'distortionNote': _distortion(best, numbers),
        }
    # The winner has to survive its own rejections: a candidate whose anti-cheat note is a
    # *hard* rejection (no derived series, no unit, sub-unit counts) cannot be drawn.
    winner = next((row for row in ranked
                   if not any('先要由数值层' in item['why'] or '没有单位' in item['why']
                              or '小于 1' in item['why'] for item in row['rejected'])),
                  None)
    if winner is None:
        return {**out, 'id': 'none', 'grammar': '', 'motif': '',
                'rule': 'all-candidates-refused',
                'reason': '每个候选都被三条防作弊约束之一否决'}
    return {
        **out,
        'id': winner['id'],
        'grammar': winner['grammar'],
        'motif': winner['motif'],
        'rule': 'contrast-floor',
        'amp_raw': winner['amp_raw'],
        'amp_eff': winner['amp_eff'],
        'discount': winner['discount'],
        'resolution': winner['resolution'],
        'rejected': ([{'id': row['id'],
                       'why': (f'resolution {row["resolution"]:.3f} 低于最佳 '
                               f'{winner["resolution"]:.3f}'
                               f'（可分辨 {row["legibility"]:.2f} · 保真 '
                               f'{row["fidelity"]:.2f} · 折扣 {row["discount"]:.2f}）')}
                      for row in ranked[1:]]
                     + [{'id': winner['id'], 'why': item['why']}
                        for item in winner['rejected']]),
        'reason': reason_for(winner, numbers, ranked),
        'distortionNote': _distortion(winner, numbers),
    }


def reason_for(winner: dict, numbers, ranked) -> str:
    """One sentence, and it has to mention the data's *structure* (规格 §3).

    "Because it looks good" is what this field exists to forbid. So the sentence states
    what the numbers are like — how many, how far apart, whether they are ordered — and
    what that structure costs the channels that do not fit it.
    """
    count = len(numbers)
    peak = max(numbers)
    low = min(numbers)
    gap = peak - low
    runner = ranked[1]['id'] if len(ranked) > 1 else ''
    structure = (f'{count} 个值，跨度 {gap:g}／量程 {max(abs(v) for v in numbers):g}'
                 f'（{spread(numbers):.0%}）')
    if winner['id'] == 'position':
        tail = '用共同轴上的位置，间隔按数值等距，读者能直接比间隔。'
    elif winner['id'] == 'length':
        tail = '长度零点是零，比例保得住，读者能用标度核对。'
    elif winner['id'] == 'order':
        tail = '这组值只保证次序、不保证间隔，用次序轴；画成并列条会把"顺序"说成"类目"。'
    elif winner['id'] == 'timeline-stack':
        tail = ('按时间轴堆叠：读者能看出哪几笔落在同一年，而不是四根并列的条。')
    elif winner['id'] == 'area':
        tail = '面积编码，读者读的是边长；折扣 0.60 已经把这层误差算进去了。'
    elif winner['id'] == 'thickness':
        tail = '环厚编码，边界难判，折扣 0.65；只在它是唯一零点真实的选择时使用。'
    elif winner['id'] == 'count':
        tail = '计数编码，只能整数；这组值的粒度容得下。'
    elif winner['id'] == 'density':
        tail = '点阵密度，要数才读得出；折扣 0.55 已计入。'
    elif winner['id'] == 'angle':
        tail = '角度编码，饼图类的经典误差，折扣 0.70。'
    else:
        tail = ''
    return f'{structure}；{tail}' + (f'次优 {runner} 的分更低。' if runner else '')


# ------------------------------------------------------------------ records ---
def as_report(record: dict) -> dict:
    """The fields that go into `content-report.json` (规格 §3 的输出格式).

    `form` and `searchedGrammar` are added to the spec's list: §3 names `grammar`, and the
    engine needs the *drawable* form it settled on as well as the grammar the search named,
    because the two differ whenever the winning grammar has no renderer (see
    `compose._search_encoding`). A report that showed only `grammar` would say "we drew a
    dotfield" about a page holding a slope.
    """
    keep = ('id', 'grammar', 'motif', 'amp_raw', 'amp_eff', 'discount', 'resolution',
            'legibility', 'fidelity', 'transfer', 'channel',
            'rejected', 'reason', 'rule', 'spread', 'distortionNote', 'form',
            'searchedGrammar')
    return {key: record.get(key) for key in keep}
