"""承诺兑现：作者说了这本册子要干什么，机器核对它有没有做。

**这一层要解决的是「只罚不奖」的单一方向，而不是给胆量打分。**

一份 12 页的调研报告，3 页 `timid`（最大字号 40/64/64pt，最大图元 13–15%），
`verdict` 仍然是 `pass`。作者（模型）全程只优化两件事——「0 blocker」和「不违反
12 条禁令」；「这一页够不够响」不在它的目标函数里，因为**没有东西量它**。于是能力没被调用，
交出来的是「不平庸地错」而不是「敢」。

### 为什么不打分

奖胆会引入分数，分数会被凑——这条在 `STATUS.md` 里有实测：一本层数 462 的册子，
`statement` 页的决定数正好 20 / 20 / 26，`data` 页正好 40 / 56，贴着表格排。

所以这一层**不产生任何可加的分数**，它只做一件事：**核对作者的承诺与页面的事实是否一致。**
凑分的人会怎么做？他要么写一句含糊的话（无法核对 → 直接判为无效承诺），要么写一句具体的
（那就真的得画出来）。**含糊的承诺会被拒收，这是防凑的全部机制。**

### 承诺长什么样

写在 `deck.intent` 里，六个可核对的键。**每一个都只说「要发生什么」，不说「怎么画」**——
没有一处是手法，所以抄不成模板：

| 键 | 作者说什么 | 机器核对什么 |
|---|---|---|
| `stake` | 这本册子只能在哪一页兑现 | 那一页是不是全册最响 |
| `turn` | 读者在第几页第一次停下来 | 那一页与相邻页的音量差 |
| `restraint` | 哪一页故意什么都不做 | 那一页确实是全册最静 |
| `single` | 哪一页只放一个东西 | 那一页的文字层数 |
| `extreme` | 全册要有一次尺度拉到底 | 最大字号跨度达到过多少 |
| `promise` | 一句读者读完要能带走的话 | 它是否逐字出现在某一页上 |

前五个量的是「说的和画的一样吗」；`promise` 量的是「你写下来的那句话，读者真的看得到吗」。
`promise` 是从 `number-read` 那条判据的教训里来的：**一个只写在决定记录里、没印在页面上的
主张，读者拿不走。**

### 每条 code 都是字面量

`scripts/_codes.py` 靠 `code='...'` 这个形态认出一条款。**所以这里不写转发 code 参数的助手**
——第一版写了一个 `emit(code, ...)`，三个 code 全部对普查隐形，`_r21_codes.py --check` 照样
报 86/86，而三条真判据没有任何一行归类。写死字面量是这里唯一正确的写法。
"""
from __future__ import annotations

from typing import Any

# `Finding` and `PageAudit` live in `audit.py`; importing them at module level would be a
# cycle, because `audit` is the module that calls this one. The import is deferred into
# `check`, which runs long after both modules have loaded.

# Everything a `deck.intent` may claim. **Deliberately short.** Every key here is checkable
# against a reading that already exists; a key that could not be checked would become a
# place to write something impressive and never prove it, which is what this layer is against.
INTENT_KEYS = ('stake', 'turn', 'restraint', 'single', 'extreme', 'promise')

# Below this the difference between two pages' loudness is not a difference a reader feels.
# A reading, not a standard: 1.35× is where "this page is quieter" stops being arguable.
TURN_CONTRAST = 1.35

# How far ahead the loudest page must be before it is *the* loudest page.
#
# **This exists because a tie read as a win.** Measured on a real 8-page deck: the
# claimed page and another both came out at 0.408, `sorted` broke the tie by list order,
# and the report said "它确实是全册最响的一页（0.408 vs 次之 0.408）" — a sentence that
# contradicts itself. A reader cannot tell which page is the payoff when two are equally
# loud, so the promise has not been kept; it has merely not been refuted.
#
# Half of `TURN_CONTRAST`, because "is this the loudest" is a weaker question than
# "does the reader feel a jump here" — it does not need a felt difference, just a
# decided one. Below this, the deck has not made up its mind.
_STAKE_MIN_LEAD = 1.10

# A page claiming `single` may carry this many text layers beyond its load-bearing one.
# Beyond it the page is not "one thing", it is "one thing plus a caption plus a source plus
# a folio" — which is a different claim.
SINGLE_TEXT_SLACK = 3

# `extreme` is honoured when some page reaches this type span. The audit already uses 20 in
# `_check_type_span`; it is restated here so this module reads on its own, and
# `test_stake_intent.py` asserts the two agree so they cannot drift.
EXTREME_SPAN = 20.0

# Below this page count an empty `deck.intent` is not reported. A one- or two-page spec is a
# probe or a single sheet; there is no deck-level shape for a claim to be about, and asking
# for one would train the author to write filler. `timid-page` uses the same threshold for
# the same reason.
DEADLINE_PAGES = 3


def loudness(row: dict[str, Any]) -> float:
    """One comparable number per page: how much of the canvas this page dares to use.

    Deliberately crude. It is only ever used to rank pages against each other inside one
    deck ("is this the loudest page?"), never against a target, so a crude monotone measure
    is enough and a refined one would invite the reader to treat it as a score.

    **`crop` is excluded, and a measurement taught me why.** The first version counted it
    and a real 12-page deck's *cover* came out loudest — purely because a full-bleed
    photograph is cropped by definition (0.438) while every text page crops nothing (0.000).
    That is not nerve, it is the arithmetic of filling a 16:9 frame with a square photo.
    `bold.crop` is still reported per page; it is just not comparable the way `edge` and
    `cross` are.

    **`lead` sits below the structural readings, and that is the second correction.** The
    second version weighted biggest-font heavily, so a 92px cover title could never be
    out-louded by a 72px statement page — the author could push the statement to 92 and the
    reading would not move, while the geometry broke underneath. A page that reaches the
    canvas edge, crosses it with a band, or stacks two layers on purpose is claiming more
    than a page with a big word in the middle.
    """
    bold = row.get('bold') or {}
    structural = max(
        float(bold.get('cross') or 0) / 10.0,
        float(bold.get('edge') or 0) / 20.0,
        float(bold.get('overlay') or 0) / 20.0,
    )
    span = float(row.get('typeSpan') or 1.0)
    type_share = float(row.get('lead') or 0.0)
    return round((structural + type_share / 4.0) * (1.0 + min(span, EXTREME_SPAN) / EXTREME_SPAN), 6)


def _page_index(spec, reference: Any) -> int | None:
    """Resolve a `stake` / `turn` / … value to a page index.

    Accepts a page id, a 1-based number, or a 1-based number as a string, because all three
    are what an author naturally writes and rejecting two of them would produce a finding
    about the claim's spelling rather than its truth.
    """
    ids = [page.label() for page in spec.pages]
    if isinstance(reference, str) and reference in ids:
        return ids.index(reference)
    try:
        number = int(reference)
    except (TypeError, ValueError):
        return None
    if 1 <= number <= len(spec.pages):
        return number - 1
    return None


def _missing_page(label: str, key: str, intent: dict, spec) -> Any:
    from .audit import Finding
    return Finding(code='stake-unreadable', severity='info', page='deck',
                   message=f'deck.intent.{key} 指向「{intent[key]}」，但这份 spec 里没有这一页。',
                   fix=f'写页面的 id（如 "{spec.pages[0].label()}"）或第几页数字',
                   evidence={'claimed': intent[key],
                             'pages': [page.label() for page in spec.pages]})


def check(spec, rows: list[dict[str, Any]], audits) -> None:
    """Verify every claim in `deck.intent` against the page readings. Never scores.

    Every finding is `info`: the author is free to withdraw a claim instead of honouring it —
    withdrawing is a decision, not a defect. What this refuses to allow is **a claim that was
    never checked**, and — for a deck long enough to be a deck — **no claim at all**.

    ### Why an empty `deck.intent` is itself reported

    The first version said nothing when nothing was claimed, so the cheapest way to pass this
    layer was to write no claims. That is the same hole the layer was built to close: a
    3-page-timid deck shipped with `pass` because no reading asked whether it was good, and
    "write no claims" would have shipped it again for the same reason. So silence is reported.

    **The threshold is three pages**, because a reading that cannot be acted on is noise. A
    one- or two-page spec is a probe or a single sheet, not a book; there is no deck-level
    shape for a claim to be about, and demanding one would train the author to write filler.
    Same reasoning, same number as `timid-page`, which also only speaks at three pages and up.
    """
    deck = (getattr(spec, 'raw', None) or {}).get('deck') or {}
    intent = deck.get('intent')

    from .audit import Finding, PageAudit
    findings = audits.setdefault('deck', PageAudit(page='deck', role='deck')).findings

    if not isinstance(intent, dict) or not intent:
        # A book that committed to nothing has nothing that could have been broken, and that
        # is the point: no claim is also the reason nothing was ever checked.
        if len(spec.pages) >= DEADLINE_PAGES:
            findings.append(Finding(
                code='stake-absent', severity='info', page='deck',
                message=f'这本册子有 {len(spec.pages)} 页，但 deck.intent 是空的——'
                        f'**没有任何承诺，也就没有任何东西在阻止它平庸。**'
                        f'没有一句“这本册子要干什么”的册子，只能靠「每页都不出错」交出去，'
                        f'而每页都不出错的结果，是一本记不住的册子。',
                fix='写一条就够，不必六条都写：`stake`（这本册子只能在哪一页兑现）最容易落笔，'
                    '`promise`（读者要带走的那句话）最有价值。写法见 skill「把盘问写进 spec」',
                evidence={'pages': len(spec.pages), 'threshold': DEADLINE_PAGES,
                          'supported': list(INTENT_KEYS)}))
        return

    unknown = [key for key in intent if key not in INTENT_KEYS]
    if unknown:
        findings.append(Finding(
            code='stake-unreadable', severity='info', page='deck',
            message=f'deck.intent 里有核对不了的键：{"、".join(unknown)}。'
                    f'这一层只核对 {len(INTENT_KEYS)} 种可验证的承诺'
                    f'（{", ".join(INTENT_KEYS)}）——写一个机器读不懂的承诺，等于没承诺。',
            fix='把这几个键删掉，或改成上面六种之一；留着它们不会让册子更好，'
                '只会让「我承诺过」变成一句空话',
            evidence={'unknown': unknown, 'supported': list(INTENT_KEYS)}))

    by_label = {row.get('page'): row for row in rows}
    if not by_label:
        return
    ranked = sorted(rows, key=loudness, reverse=True)
    loudest, quietest = ranked[0], ranked[-1]

    # ---- stake: the page the deck pays off on must be the loudest --------------------
    if 'stake' in intent:
        index = _page_index(spec, intent['stake'])
        if index is None:
            findings.append(_missing_page('stake', 'stake', intent, spec))
        else:
            label = spec.pages[index].label()
            mine, top = loudness(by_label.get(label) or {}), loudness(loudest)
            if label != loudest.get('page'):
                findings.append(Finding(
                    code='stake-unbacked', severity='info', page='deck',
                    message=f'你说这本册子只能在 {label} 兑现，但全册最响的是 '
                            f'{loudest.get("page")}（{top:.3f} vs {mine:.3f}）。'
                            f'**读者不会在你说的地方停下来，会在 louder 的那页停下来。**',
                    fix=f'两条路都成立：让 {label} 真的成为最响（它现在最大图元占画布不到 18%），'
                        f'或者把 stake 改到 {loudest.get("page")}。'
                        f'**第三条不成立：什么都不改。**',
                    evidence={'claimed': label, 'claimedLoudness': mine,
                              'loudest': loudest.get('page'), 'loudestLoudness': top}))
            else:
                runner_up = loudness(ranked[1]) if len(ranked) > 1 else mine
                # **并列第一不算兑现。**
                #
                # 第一次实测撞出来的：`sorted` 遇到两个 0.408 会按原次序排出胜负，
                # 于是报告写「它确实是全册最响的一页（0.408 vs 次之 0.408）」——
                # 一句话自相矛盾。**两页一样响，读者分不出哪一页是兑现场，
                # 那条承诺就没有兑现，只是没被反驳。**
                #
                # `TURN_CONTRAST` 是"读者能感觉到的差"，这里用它的一半当"不是并列"的下限：
                # 差得比这更少，就是这一次没有分出主次。
                #
                # **单页的册子不可能是并列。** `runner_up` 在没有第二页时退回 `mine`，
                # 于是 `mine / runner_up == 1.0 < 1.10` —— 判成并列，接着去取
                # `ranked[1]` 就 IndexError，整个 compose 崩掉。实测撞出来：一页 spec
                # 写了 `stake`，`compose` 直接 refused，堆栈落在这一行。
                # 一页没有"次之"，它要么是唯一的最响，要么根本无话可说。
                runner_up = loudness(ranked[1]) if len(ranked) > 1 else None
                tied = (runner_up is not None and runner_up > 0
                        and mine / runner_up < _STAKE_MIN_LEAD)
                if tied:
                    findings.append(Finding(
                        code='stake-unbacked', severity='info', page='deck',
                        message=f'{label} 和 {ranked[1].get("page")} 一样响'
                                f'（{mine:.3f} : {runner_up:.3f}）——**并列第一不是第一。**'
                                f'两个同样响的页面，读者分不出哪一页是这册子兑现的地方，'
                                f'于是那句承诺只是没被反驳，不是被兑现了。',
                        fix=f'两条路都成立：让 {label} 压过 {ranked[1].get("page")} '
                            f'（差到 {_STAKE_MIN_LEAD:.2f}× 以上），'
                            f'或者承认这册子兑现的地方其实是那两页，把 stake 改成其中一页并让另一页退。'
                            f'**第三条不成立：让它们继续一样响。**',
                        evidence={'claimed': label, 'loudness': mine,
                                  'runnerUp': runner_up,
                                  'threshold': _STAKE_MIN_LEAD}))
                elif runner_up is None:
                    # 一页的册子：最响就是它自己，这句承诺没有可比的对象，成立。
                    findings.append(Finding(
                        code='stake-met', severity='info', page='deck',
                        message=f'这本册子只有 {label} 一页，它就是最响的那一页。'
                                f'**单页没有「次之」可比，这条只是记录，不是评价。**',
                        fix='不用改这一条',
                        evidence={'claimed': label, 'loudness': mine, 'pages': 1}))
                else:
                    findings.append(Finding(
                        code='stake-met', severity='info', page='deck',
                        message=f'你承诺在 {label} 兑现，它确实是全册最响的一页'
                                f'（{mine:.3f} vs 次之 {runner_up:.3f}）。这条成立。',
                        fix='不用改这一条',
                        evidence={'claimed': label, 'loudness': mine,
                                  'runnerUp': runner_up}))

    # ---- turn: where the reader stops for the first time -----------------------------
    if 'turn' in intent:
        index = _page_index(spec, intent['turn'])
        if index is None:
            findings.append(_missing_page('turn', 'turn', intent, spec))
        else:
            order = [page.label() for page in spec.pages]
            label = order[index]
            neighbours = [by_label.get(order[i]) for i in (index - 1, index + 1)
                          if 0 <= i < len(order)]
            neighbours = [item for item in neighbours if item]
            if neighbours:
                mine = loudness(by_label.get(label) or {})
                peak = max(loudness(item) for item in neighbours)
                ratio = (mine / peak) if peak else 0.0
                if ratio < TURN_CONTRAST:
                    findings.append(Finding(
                        code='stake-unbacked', severity='info', page='deck',
                        message=f'你说读者第一次停下来是在 {label}，但它和相邻页一样响'
                                f'（{mine:.3f} vs {peak:.3f}，差 {ratio:.2f}×，读者察觉不到）。'
                                f'**停顿靠落差，不靠这一页本身有多重。**',
                        fix=f'让 {label} 比相邻页响出 {TURN_CONTRAST:g}× 以上，'
                            f'或把 turn 改到全册真正的第一个峰值',
                        evidence={'claimed': label, 'ratio': round(ratio, 3),
                                  'threshold': TURN_CONTRAST}))
                else:
                    findings.append(Finding(
                        code='stake-met', severity='info', page='deck',
                        message=f'{label} 比相邻页响 {ratio:.2f}×，这个停顿站得住。',
                        fix='不用改这一条',
                        evidence={'claimed': label, 'ratio': round(ratio, 3)}))

    # ---- restraint: the page that deliberately does nothing must be quietest ---------
    if 'restraint' in intent:
        index = _page_index(spec, intent['restraint'])
        if index is None:
            findings.append(_missing_page('restraint', 'restraint', intent, spec))
        else:
            label = spec.pages[index].label()
            mine, floor = loudness(by_label.get(label) or {}), loudness(quietest)
            # **Quietest has the same tie problem as loudest, and it was fixed later.**
            #
            # The `stake` branch above learned this on a real 8-page deck: `sorted` breaks
            # ties by list order, so "0.408 vs 0.408" got reported as a win. This branch
            # kept the old shape until the `cross` fix on 2026-12-03 made a real deck hit
            # it: with the fake reading gone, four pages tied at 0.022 and the report read
            # `全册最静的是 p11-where（0.022 < 0.022）` — a sentence that refutes itself.
            #
            # A tie is not "somebody else is quietest", it is "you did not establish which
            # page is quietest". Same verdict (`stake-unbacked`), different sentence,
            # because the repair is different: silence that is not decided reads as an
            # unfinished page, and the fix is to make the claimed page quieter than the
            # crowd — not to rename the claim to whichever page sorted last.
            #
            # **A one-page deck cannot tie here, and the guard is explicit anyway.**
            # Unlike the `stake` branch above — which really did crash on a one-page spec,
            # because `runner_up` fell back to `mine` and `mine / mine` reads as a tie —
            # this branch short-circuits first: with one page, `label` *is* the quietest
            # page, so `label != quietest` is False and neither tie nor "wrong page" can
            # fire. `runner_up` is still guarded to `None` so the evidence dict cannot
            # carry a number that means nothing.
            runner_up = loudness(ranked[-2]) if len(ranked) > 1 else None
            tied = label != quietest.get('page') and floor > 0 and mine / floor < _STAKE_MIN_LEAD
            if tied:
                findings.append(Finding(
                    code='stake-unbacked', severity='info', page='deck',
                    message=f'{label} 和 {quietest.get("page")} 一样静'
                            f'（{mine:.3f} : {floor:.3f}）——**并列最静不是「故意不做」。**'
                            f'读者看到的是两页同样没画完，而不是两页同样从容。',
                    fix=f'让 {label} 比相邻页明显更空（差到 {_STAKE_MIN_LEAD:.2f} 倍以上），'
                        f'或者承认留白其实是全册的常态、把 restraint 删掉。'
                        f'**第三条不成立：把 restraint 改到 {quietest.get("page")} 也不算——'
                        f'那只是换一个同样静的名字。**',
                    evidence={'claimed': label, 'loudness': mine,
                              'quietest': quietest.get('page'), 'quietestLoudness': floor,
                              'runnerUp': runner_up, 'threshold': _STAKE_MIN_LEAD}))
            elif label != quietest.get('page'):
                findings.append(Finding(
                    code='stake-unbacked', severity='info', page='deck',
                    message=f'你说 {label} 是故意什么都不做的那页，但全册最静的是 '
                            f'{quietest.get("page")}（{floor:.3f} < {mine:.3f}）。'
                            f'**留白留错了页，同一片白就从「从容」变成「没画完」。**',
                    fix=f'要么让 {label} 真的空下来，要么把 restraint 改到 '
                        f'{quietest.get("page")}',
                    evidence={'claimed': label, 'loudness': mine,
                              'quietest': quietest.get('page'), 'quietestLoudness': floor}))
            else:
                findings.append(Finding(
                    code='stake-met', severity='info', page='deck',
                    message=f'{label} 确实是全册最静的一页，这个「故意不做」成立。',
                    fix='不用改这一条',
                    evidence={'claimed': label, 'loudness': mine}))

    # ---- single: the page with one thing must carry one thing ------------------------
    if 'single' in intent:
        index = _page_index(spec, intent['single'])
        if index is None:
            findings.append(_missing_page('single', 'single', intent, spec))
        else:
            page = spec.pages[index]
            texts = [element for element in page.elements if element.kind == 'text']
            allowed = 1 + SINGLE_TEXT_SLACK
            if len(texts) > allowed:
                findings.append(Finding(
                    code='stake-unbacked', severity='info', page='deck',
                    message=f'你说 {page.label()} 只放一个东西，但它有 {len(texts)} 层文字。'
                            f'**「一个东西」不是「一个主角加一圈说明」，'
                            f'后者读者看到的是一个信息块。**',
                    fix=f'把这页的文字层砍到 {allowed} 层以内（主角 + 至多三行注），'
                        f'或者改口——它其实是一个信息页，不是单物页',
                    evidence={'claimed': page.label(), 'textLayers': len(texts),
                              'allowed': allowed,
                              'loudness': loudness(by_label.get(page.label()) or {})}))
            else:
                findings.append(Finding(
                    code='stake-met', severity='info', page='deck',
                    message=f'{page.label()} 只有 {len(texts)} 层文字，「一个东西」成立。',
                    fix='不用改这一条',
                    evidence={'claimed': page.label(), 'textLayers': len(texts)}))

    # ---- extreme: somewhere the scale must be pulled all the way --------------------
    if 'extreme' in intent:
        best_label, best = max(
            ((row.get('page'), float(row.get('typeSpan') or 0.0)) for row in rows),
            key=lambda item: item[1])
        if best < EXTREME_SPAN:
            findings.append(Finding(
                code='stake-unbacked', severity='info', page='deck',
                message=f'你说全册要有一次尺度拉到底，但最大字号跨度只有 {best:.1f}×'
                        f'（{best_label}）。**加宽跨度的正确做法是让最小那档真的小下去，'
                        f'不是把最大的继续放大**——标题已经够大了，再大只是堆字。',
                fix=f'把某一页的脚注/出处/单位降到 10px 左右并声明 voiceRegister: "note"，'
                    f'跨度立刻翻倍；目标 {EXTREME_SPAN:g}×',
                evidence={'claimed': intent['extreme'], 'maxSpan': best,
                          'page': best_label, 'target': EXTREME_SPAN}))
        else:
            findings.append(Finding(
                code='stake-met', severity='info', page='deck',
                message=f'{best_label} 的字号跨度到了 {best:.1f}×，这一条成立。',
                fix='不用改这一条',
                evidence={'maxSpan': best, 'page': best_label}))

    # ---- promise: the sentence the reader leaves with must be on a page -------------
    if 'promise' in intent:
        wanted = str(intent['promise'] or '').strip()
        if not wanted:
            findings.append(Finding(
                code='stake-unreadable', severity='info', page='deck',
                message='deck.intent.promise 是空的。空的承诺不算承诺。',
                fix='写一句你希望读者带走的话，或者把这个键删掉',
                evidence={'claimed': wanted}))
        else:
            haystack = []
            for page in spec.pages:
                for element in page.elements:
                    if element.kind not in ('text', 'number'):
                        continue
                    haystack.append(str(element.raw.get('text') or ''))
                    for group in element.raw.get('runs') or []:
                        for run in (group if isinstance(group, list) else [group]):
                            if isinstance(run, dict):
                                haystack.append(str(run.get('text') or ''))
            # An author who writes a sentence and then sets it with a line break inside it
            # has still printed the sentence. Whitespace is not a claim.
            if ''.join(wanted.split()) in ''.join('\n'.join(haystack).split()):
                findings.append(Finding(
                    code='stake-met', severity='info', page='deck',
                    message='你写下的那句话确实印在页面上，读者拿得走。',
                    fix='不用改这一条', evidence={'promise': wanted}))
            else:
                findings.append(Finding(
                    code='stake-unbacked', severity='info', page='deck',
                    message=f'deck.intent.promise 写着「{wanted}」，但这句话没有出现在任何一页上。'
                            f'**写在决定记录里的主张，读者拿不走——他不读你的 spec，他只读页面。**',
                    fix='把这句话真的印到某一页上（这是全册最该记住的一句），'
                        '或者换个说法，改用页面已有的那句',
                    evidence={'promise': wanted}))


def summary(spec) -> dict[str, Any]:
    """What the deck claimed, for the tool's return value. Empty when nothing was claimed."""
    intent = ((getattr(spec, 'raw', None) or {}).get('deck') or {}).get('intent')
    if not isinstance(intent, dict):
        return {}
    return {key: value for key, value in intent.items() if key in INTENT_KEYS}
