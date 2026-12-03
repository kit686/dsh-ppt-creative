"""回执必须点名一个元素，并给出它的真实尺寸。

**这条补的是「自述」最后一个洞：说得出来，但空口说。**

在此之前，一页不够响时，作者写一句 `timidReply` 就能过——哪怕那句话是
「就这样」。机器只检查它非空，查不了它有没有在说这一页。

现在改成必须**点名 + 报数**：

    "timidReply": "承重物是 case-l1-f→case-l3-f 这组连接线，纵向跨 282px"

机器核对两件事，都查得出：

1. **那个名字在这一页上存在吗。** 编不出来——finding 里印的是「最大字号 40pt」，
   从来没印过任何元素名，所以想通过就得自己去认哪几条是承重物。
2. **报的尺寸对不对。** px 档 ±8px，因为 `text` 的高度是引擎按字号算出来的，
   作者手算会有几像素出入；而一个凭空写的数不会刚好落在这个范围内。
   百分数档另算（±1.5 个百分点，宽/高/面积三种口径都试），因为 `audit` 的 fix 文案
   和 skill 都在教作者写「占画布多少 %」——**规范和判的实现必须是同一个**。

**为什么这比「必须带数字」强。** 那种写法能被抄：`timid-page` 的 message 里就印着
「最大字号 40pt」，照抄一遍即可。元素名不在任何 finding 里，只能自己认。

**它证明什么、不证明什么，要说清。**

它证明两件事：
1. **作者认定了这一页上的某一个元素**（名字不在任何 finding 里，编不出来）；
2. **那个元素确实有他报的那个尺寸**（量得对不上就驳回）。

它**不**证明「作者回去看过渲染图」——**那个尺寸就在他自己写的 spec 里**
（`x/y/w/h` 是他填的），不看图也算得出来。所以这一层拦的是「空口说」和「点名点不到」，
不是「没看图」。这一句必须写清，因为说重了会让人以为这里有一道肉眼验证。

它也不证明那个认定是对的：点错了元素机器不会知道，但点错之后那句话和实际重的东西
对不上，人一眼看得出来。
"""
from __future__ import annotations

import re

from .common import CANVAS_H, CANVAS_W

# 报出来的尺寸允许这么大误差。文字层的高度是引擎按 `size × lineHeight × 1.204 × 行数`
# 算的，作者按 1.2 手算会有几像素出入；而一个编出来的数不会恰好落在窗口里。
SIZE_TOLERANCE_PX = 8.0

# 报成百分数时允许这么大误差，单位是百分点。
#
# **8px 在 1280px 的画布上是 0.6%，所以 1.5 个百分点比 px 那档更松**——但松得有道理：
# 百分数是作者心算出来的（343/1280 = 26.8%，他会写 27%），而且「占画布多少」可以指宽、
# 指高、也可以指面积，三种口径差得远。松到这里仍然抄不动：一个编出来的数只有很少几种
# 写法会恰好落进三个口径之一的窗口。
PERCENT_TOLERANCE = 1.5

# 数字后面跟一个尺寸单位才算「报了一个尺寸」。裸数字不算：`40` 可能是字号，也可能
# 是页码；`282px` / `282 像素` / `占 47%` 都是明确在说这块东西多大。
#
# **两档必须分开收，因为它们的量纲不同。** 第一版把 `%` 也塞进 `SIZE_PATTERNS`，然后
# 拿它去和 px 比——`abs(604 - 47) <= 8` 永远是假，于是**手册和 findning 的 fix 都在教
# 作者写「占画布多少 %」，而判据一次都没认过**。写给人看的规范和判的实现必须是同一个。
SIZE_PATTERNS = (
    re.compile(r'(\d+(?:\.\d+)?)\s*(?:px|像素)', re.I),
    re.compile(r'(\d+(?:\.\d+)?)\s*%'),
)


def _span(element) -> tuple[float, float, float, float, float]:
    """(x, y, w, h, 该元素可被引用的最长边)。

    **线的 w/h 都是 0，长度在 `x2/y2` 里。** 只读 `w/h` 会把每一条线都报成 0×0，
    于是「连接线跨 282px」这种最该被引用的承重物反而永远对不上——实测 p07 的
    `case-l1-f→case-l3-f` 走的就是这条路径。
    """
    x, y, w, h = element.x, element.y, element.w, element.h
    raw = element.raw
    if element.kind == 'line':
        x2 = float(raw.get('x2', x + w) or 0.0)
        y2 = float(raw.get('y2', y + h) or 0.0)
        w = abs(x2 - x)
        h = abs(y2 - y)
    return x, y, w, h, max(w, h)


def verify(page, reply: str) -> tuple[bool, str, dict]:
    """Does this reply name something on the page and report a true size?

    Returns ``(ok, why_not, evidence)``. A reply that names nothing is not accepted:
    the whole point is that naming a thing is the act of judgement being asked for.
    """
    named = []
    for element in page.elements:
        name = str(element.raw.get('name') or '').strip()
        if name and name in reply:
            named.append((name, element))
    if not named:
        return False, (
            '回执没有点名这一页上的任何元素。**要写出承重物是哪一个**——'
            '比如 "承重物是 case-l1-f 到 case-l3-f 这组连接线"——'
            '因为「认出哪个是承重物」正是这一步要你做的判断，'
            '而 finding 里从来不印元素名，抄不到'), {}

    # **两档分开比。** px 和 % 是两个量纲，混在一起比永远对不上——`%` 这一档曾经
    # 因此一次都没通过，而 fix 文案还在教作者写它。
    pixel_values = [float(value) for value in SIZE_PATTERNS[0].findall(reply)]
    percent_values = [float(value) for value in SIZE_PATTERNS[1].findall(reply)]
    reported = pixel_values + percent_values
    if not reported:
        return False, (
            f'回执点名了 {named[0][0]}，但没有报出它的尺寸。'
            f'**报一个数**（多少 px、占画布多少 %），机器才能核对你是不是真的看了这一页'), {
            'named': [name for name, _ in named]}

    # One reported number matching one named element is enough: an author who writes
    # "case-l1-f 到 case-l3-f 跨 282px" is describing the span between two named things,
    # and the span is real. Requiring a match per number would fail the natural sentence.
    best = None
    for name, element in named:
        _, _, w, h, longest = _span(element)
        for value in pixel_values:
            for actual, label in ((w, 'w'), (h, 'h'), (longest, 'max-edge')):
                if actual and abs(actual - value) <= SIZE_TOLERANCE_PX:
                    best = (name, value, actual, label)
                    break
            if best:
                break
        if best:
            break
        if not percent_values:
            continue
        # 百分数：宽 / 高 / 面积三种口径都试。「占画布 47%」在作者心里可以是其中任何一种，
        # 三种都算他量过——这一层问的是「有没有真的去量」，不是「按哪个口径报」。
        shares = (
            (w / CANVAS_W * 100.0, 'width%'),
            (h / CANVAS_H * 100.0, 'height%'),
            (w * h / (CANVAS_W * CANVAS_H) * 100.0, 'area%'),
        )
        for value in percent_values:
            for actual, label in shares:
                if actual and abs(actual - value) <= PERCENT_TOLERANCE:
                    best = (name, value, round(actual, 2), label)
                    break
            if best:
                break
        if best:
            break
    if best is None:
        name, element = named[0]
        _, _, w, h, longest = _span(element)
        as_px = f'它是 {w:g}×{h:g}px（最长边 {longest:g}px）'
        if percent_values and not pixel_values:
            as_px += (f'，占画布 宽 {w / CANVAS_W * 100:.1f}% / 高 {h / CANVAS_H * 100:.1f}%'
                      f' / 面积 {w * h / (CANVAS_W * CANVAS_H) * 100:.1f}%')
        shown = '、'.join(f'{v:g}' for v in reported)
        return False, (
            f'回执里报的数（{shown}）'
            f'和 {name} 的实际尺寸对不上：{as_px}。'
            f'**要么换一个数，要么换一个元素——这说明那句话不是从这一页上读来的**'), {
            'named': [n for n, _ in named], 'reported': reported,
            'actual': {'w': w, 'h': h, 'maxEdge': longest}}

    name, value, actual, label = best
    return True, '', {'named': name, 'reported': value, 'actual': actual, 'matched': label}
