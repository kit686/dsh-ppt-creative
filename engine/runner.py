"""Subprocess entry point: one command, one JSON payload, one JSON result.

The Host half spawns this with ``python runner.py <command>``, writes a JSON
object to stdin, and reads back everything after the ``__PPTC_RESULT__`` marker
on stdout. Anything the engine prints (progress, library noise, PowerPoint's own
chatter) stays before the marker and never corrupts the response.

Commands
    check      spec  -> geometry findings, no render (sub-second)
    build      spec  -> .pptx
    render     .pptx -> PNG pages + contact sheet
    audit      spec (+ .pptx) -> design report
    compose    build + render + audit in one pass
    families   list the font families the metric engine can measure

Every handler returns JSON-serialisable data; failures are reported as
``{"ok": false, "error": ...}`` with a non-zero exit so the tool layer can show
the reason instead of a stack trace.
"""

from __future__ import annotations

import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

MARKER = '__PPTC_RESULT__'


# ------------------------------------------------------------------ helpers --

def emit(data, code=0):
    payload = json.dumps({'ok': code == 0, 'data': data}, ensure_ascii=False)
    write_result(payload)
    raise SystemExit(code)


def fail(message, detail=None, code=1):
    payload = json.dumps({'ok': False, 'error': message, 'detail': detail},
                         ensure_ascii=False)
    write_result(payload)
    raise SystemExit(code)


def write_result(payload: str) -> None:
    """Write the result marker + JSON as UTF-8 regardless of console code page."""
    blob = ('\n' + MARKER + '\n' + payload + '\n').encode('utf-8')
    sys.stdout.flush()
    sys.stdout.buffer.write(blob)
    sys.stdout.buffer.flush()


def deck_paths(spec_path: str):
    base = os.path.dirname(os.path.abspath(spec_path))
    return {
        'base': base,
        'out': os.path.join(base, 'out'),
    }


# ---------------------------------------------------------------- commands --

def cmd_build(payload):
    from pptc import build as build_deck
    from pptc.scene import load_spec, SpecError

    spec_path = payload.get('specPath')
    if not spec_path:
        fail('build needs specPath')
    if not os.path.exists(spec_path):
        fail(f'spec not found: {spec_path}')
    paths = deck_paths(spec_path)
    out_path = payload.get('outPath') or os.path.join(paths['out'], 'deck.pptx')
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)

    try:
        spec = load_spec(spec_path)
    except SpecError as error:
        fail('spec is invalid', '\n'.join(error.problems))

    try:
        report = build_deck(spec, out_path)
    except Exception as error:  # a spec can be valid but unrenderable
        fail(f'build failed: {error}', traceback.format_exc(limit=6))

    emit({
        'pptxPath': os.path.abspath(out_path),
        'slideCount': len(report['slides']),
        'bytes': report['bytes'],
        'slides': [
            {'id': slide['id'], 'role': slide['role'], 'shapes': slide['shapes']}
            for slide in report['slides']
        ],
        'warnings': report.get('warnings', []),
    })


def _entrance_unchecked(spec):
    """Layers that asked for an entrance and did NOT get one.

    **This existed for a month as a value nobody read.** `builder._apply_entrance` records
    every element it had to skip in `page.enter_unchecked`, and `test_entrance.py`'s own
    docstring says the point is that the engine must not "少演一个不吭声" — but the list
    reached no report, no finding, and no tool payload. A `spacer` layer with
    `enter: "rise"` compiled, rendered, and silently had no animation, forever.

    That is the same defect class as `colour-repaired` before 2026-12-03: the engine did
    something to the author's spec and said nothing, and a repair the author cannot see is
    indistinguishable from a bug they cannot fix. So it reaches the payload here, and the
    tool prints it.

    Returns `[]` when every declared entrance was written — the common case must cost
    nothing and print nothing.
    """
    rows = []
    for page in getattr(spec, 'pages', []) or []:
        for item in getattr(page, 'enter_unchecked', []) or []:
            rows.append({'page': page.label(),
                         'element': item.get('element'),
                         'why': item.get('why')})
    return rows


def _intent_summary(spec):
    """The claims the author made, echoed back — `{}` when none were made.

    `stake.summary()` existed but no caller existed with it, so the one thing an author
    most needs beside the findings — *what did I promise?* — was never returned. An
    author who writes `deck.intent` and then reads a list of `stake-met` / `stake-unbacked`
    is reading a verdict without the claim beside it.
    """
    from pptc import stake
    try:
        return stake.summary(spec)
    except Exception:                                  # noqa: BLE001
        return {}


def cmd_render(payload):
    from pptc.render import render, RenderUnavailable

    pptx_path = payload.get('pptxPath')
    if not pptx_path or not os.path.exists(pptx_path):
        fail(f'presentation not found: {pptx_path}')
    out_dir = payload.get('outDir') or os.path.join(
        os.path.dirname(os.path.abspath(pptx_path)), 'render')
    try:
        result = render(pptx_path, out_dir, width=int(payload.get('width') or 1600))
    except RenderUnavailable as error:
        fail(f'no renderer available: {error}',
             'Install Microsoft PowerPoint, or LibreOffice plus pypdfium2 '
             '(`pip install pypdfium2`).')
    except Exception as error:
        fail(f'render failed: {error}', traceback.format_exc(limit=6))

    emit({
        'renderer': result.renderer,
        'pageCount': len(result.pages),
        'pages': [os.path.abspath(p) for p in result.pages],
        'thumbnails': [os.path.abspath(p) for p in result.thumbnails],
        'contactSheet': os.path.abspath(result.contact_sheet) if result.contact_sheet else '',
        'notes': result.notes,
        'contactSheetWidth': result.width,
    })


def _stake_check(spec, audits, rendered_pages):
    """The deck's own claims, checked against the readings this module computes.

    Kept as a one-line adapter rather than importing `_force` inside `audit`: `force` is
    assembled here, `stake` knows how to read it, and neither should learn about the other.
    `audit_core` calls whatever is passed as `deck_checks` after its own checks, which means
    a claim's findings land in the same report and the same counts as everything else.
    """
    from pptc import stake
    rows = _force(spec, rendered_pages).get('pages') or []
    stake.check(spec, rows, audits)


def cmd_audit(payload):
    from pptc.scene import load_spec, SpecError
    from pptc.audit import audit, write_report

    spec_path = payload.get('specPath')
    if not spec_path or not os.path.exists(spec_path):
        fail(f'spec not found: {spec_path}')
    try:
        spec = load_spec(spec_path)
    except SpecError as error:
        fail('spec is invalid', '\n'.join(error.problems))

    paths = deck_paths(spec_path)
    os.makedirs(paths['out'], exist_ok=True)
    rendered_pages = {}
    render_result = None
    render_note = ''

    pptx_path = payload.get('pptxPath')
    if pptx_path and os.path.exists(pptx_path):
        try:
            from pptc.render import render, RenderUnavailable
            render_result = render(pptx_path, os.path.join(paths['out'], 'render'),
                                   contact=False)
            for index, page_path in enumerate(render_result.pages):
                if index < len(spec.pages):
                    rendered_pages[spec.pages[index].label()] = page_path
        except RenderUnavailable as error:
            render_note = f'render unavailable, pixel checks skipped: {error}'
        except Exception as error:
            render_note = f'render failed, pixel checks skipped: {error}'

    report = audit(spec, render_result, rendered_pages,
                   deck_checks=[_stake_check])
    report_path = payload.get('reportPath') or os.path.join(paths['out'], 'audit-report.json')
    os.makedirs(os.path.dirname(os.path.abspath(report_path)), exist_ok=True)
    write_report(report, report_path)

    # `preserve`（内容保真）已随 `pptc/preserve.py` 一起删除：v2 的 spec 不带
    # `deck.content`，这条分支一次也跑不到；而它 import 的模块已经不存在，
    # 一旦有人真写了 `deck.content`，它会以 ImportError 形式炸掉整个命令
    # （`except ContentError` 兜不住）。死代码写得像活的一样，比没有更危险。
    findings = report['findings']
    result = {
        'verdict': report['verdict'],
        'visualReview': report['visualReview'],
        'counts': report['counts'],
        'regenerate': report['regenerate'],
        'reportPath': os.path.abspath(report_path),
        **_findings_block(findings),
        'contrastUnverified': _contrast_unverified(report),
        'pageReadings': [
            {'page': page['page'], 'role': page['role'],
             'coverage': page['metrics'].get('coverage')}
            for page in report['pages']
        ],
        'note': render_note or None,
    }
    emit(result)


def _page_counts(page):
    """层数 / 决定数 / 色数 —— 与读数表（v2/readings.py 的 page_stats）同一口径。

    decisions 只数「文字 + polygon/ellipse」：装饰矩形能把层数刷高，刷不高这一列。
    全幅背景（面积 ≥98% 的 rect/image）从色数与决定数里剔掉，否则最大单体恒为 100%。
    """
    from pptc.common import CANVAS_W, CANVAS_H

    layers = texts = figures = 0
    colors = set()
    for element in page.elements:
        layers += 1
        raw = element.raw
        area = (float(raw.get('w') or 0) * float(raw.get('h') or 0)) / (CANVAS_W * CANVAS_H)
        background = area >= 0.98 and element.kind in ('rect', 'image')
        if background:
            continue
        if element.kind == 'text':
            texts += 1
        elif element.kind in ('polygon', 'ellipse'):
            figures += 1
        fill = raw.get('fill')
        if isinstance(fill, dict) and fill.get('color'):
            colors.add(str(fill['color']))
        if raw.get('color'):
            colors.add(str(raw['color']))
    return {'layers': layers, 'decisions': texts + figures, 'colors': len(colors)}


def _bold(page, spec=None):
    """胆量仪表：这一页有几处「冒险」。**只报事实，不打分，不排名。**

    `spec` 只为一件事存在：**文字层的墨迹宽度要靠 `spec.dna` 的字体族去量**，
    见下面 `cross` 那一段。它是可选参数，缺省时 `cross` 退回声明盒——但**没有任何
    生产路径走缺省分支**：`_force` 两个调用点都传 spec。留缺省只为让只看一页、
    不关心墨迹的调用方（测试夹具）不必造一份完整 spec。

    为什么需要这一组：审判只罚错、不奖胆。压字要声明 `allowOverlap`、出血要声明
    `bleed`、裁切要靠自己算，漏一处就是 blocker；而「把东西老老实实放进版心」
    零风险。风险不对称，作者（包括写这个引擎的人）就会一路收敛到最安全的放法——
    于是十二页都正确，也都可替换。

    这一组读数不给奖励，它只让「没有胆」这件事变得可见：

    - `edge`    承重物（面积最大的非背景层）碰到几条画布边（0–4）
    - `cross`   有几个内容层跨过页面竖中线或横中线（细线与页脚不算，那是框）
    - `overlay` 有几层是**声明过**的叠压（字压图、图压块）
    - `crop`    图片被裁掉的比例（1 − 可见面积 / 原图面积），最大者
    - `frame`   这一页有没有页脚框（一条 ≥600px 的横线落在下缘）

    读法不是「越多越好」：一页 `edge 0 / cross 0 / overlay 0 / crop 0` 说明它没有
    一处冒险；**一本册子至少要有两页不是这样**。页级只报，册级才有一条底线。
    """
    from pptc.common import CANVAS_W, CANVAS_H
    try:
        from PIL import Image
    except Exception:                                  # noqa: BLE001
        Image = None

    elements = list(page.elements)

    def is_ground(el):
        raw = el.raw or {}
        return bool(raw.get('bleed')) and el.w >= CANVAS_W - 1 and el.h >= CANVAS_H - 1

    def is_hairline(el):
        return (el.w >= 600 and el.h <= 2) or (el.h >= 600 and el.w <= 2)

    body = [el for el in elements if not is_ground(el)]
    hero = max(body, key=lambda el: el.w * el.h, default=None)
    edge = 0
    if hero is not None:
        if hero.x <= 2 or hero.y <= 2:
            edge += 1
        if hero.x + hero.w >= CANVAS_W - 2:
            edge += 1
        if hero.y + hero.h >= CANVAS_H - 2:
            edge += 1
        # 「几乎压到边」（<6%）也算一条：裁切常常留一点点余量
        if hero.w >= CANVAS_W * 0.94 or hero.h >= CANVAS_H * 0.94:
            edge = max(edge, 2)
    cross = 0
    for el in body:
        if is_hairline(el):
            continue
        # 「横贯」必须真的横贯：占画布六成以上宽度（或高度）才算一条横带。
        # 早先按「bbox 跨过中线」计数，于是任何一个 700px 宽的标题都算——它当然
        # 跨过中线，那是排版的基本事实，不是构图。读数一宽就会自欺：十二页全绿。
        #
        # **文字层要量墨迹，不是量声明盒。** 实测一本 13 页的册子：p11 的第 2–4 行
        # 是三个短句（「数表的个数，不数文件的份数」），各给了一个 900px 的框——
        # 框宽是为了留排版的余量，墨迹只有 343 / 243 / 238px，一个字都没跨过半边。
        # 可 `cross` 按声明宽把这三层全算成横贯，那一页于是拿到 `cross 7`，
        # 成为全册最响的一页（0.897），**而它其实是全册最安静的三页之一**。
        #
        # 更糟的是这个读数喂给了 `stake`：作者说"这册子在 p08 兑现"，判据拿 p11 那个
        # 假读数去比，永远报 `stake-unbacked`。**一个量错的东西把另一条判据也带错了。**
        #
        # 图形的声明盒就是它的墨迹（rect / image / rule 都按框画），所以只改文字。
        #
        # **这段曾经整段没跑起来，而它自己不知道。** 第一版把它写在 `_bold(page)` 里，
        # 却引用了 `spec.dna` —— `spec` 不在那个函数的作用域里。外面那个
        # `except Exception: pass` 把 `NameError` 吞掉，于是**每一个文字层都静默退回
        # 声明盒**：本意修好的那个 p11 仍然拿 `cross 7`、仍然是全册最响、`stake` 仍然
        # 被假读数喂着报 `stake-unbacked`。commit message 读起来像修好了，实测一个字没变。
        #
        # 两处改动防止复发：
        #   1. `spec` 变成显式参数，作用域错了会在第一次调用时炸出来，而不是被吞掉；
        #   2. try 只包住真正会失败的 `text_width`（字体机制），不再包住整段——
        #      静默回退的范围越小，能被藏起来的错误越少。
        measured_w, measured_h = el.w, el.h
        if el.kind in ('text', 'number') and spec is not None:
            size_px = 0.0
            try:
                size_px = float(el.raw.get('size') or 0)
            except (TypeError, ValueError):
                size_px = 0.0
            text = el.raw.get('text')
            if not text and isinstance(el.raw.get('runs'), list):
                # `runs` 的文字层没有 `text`：把各段拼起来，按本层声明的 `size` 量。
                pieces = []
                for group in el.raw['runs']:
                    for run in (group if isinstance(group, list) else [group]):
                        if isinstance(run, dict):
                            pieces.append(str(run.get('text') or ''))
                text = ''.join(pieces)
            text = str(text or '').replace('\n', '')
            if text and size_px > 0:
                role = str(el.raw.get('font') or 'body')
                dna = getattr(spec, 'dna', None)
                families = getattr(dna, 'fonts', None) or {}
                family = (dna.font(role) if role in families else role) if dna else role
                bold = str(el.raw.get('weight') or '').lower() in (
                    'bold', '600', '700', '800', '900')
                try:
                    tracking = float(el.raw.get('tracking') or 0.0)
                except (TypeError, ValueError):
                    tracking = 0.0
                try:
                    from pptc.measure import text_width
                    ink_w = text_width(text, family, size_px, bold, tracking) * 1.10
                except Exception:                      # noqa: BLE001 — font machinery only
                    ink_w = 0.0
                if ink_w > 0:
                    measured_w = min(el.w, ink_w)
                    measured_h = min(el.h, size_px * 1.204)
        wide = measured_w >= CANVAS_W * 0.6 and measured_h >= 24
        tall = measured_h >= CANVAS_H * 0.6 and measured_w >= 24
        if wide or tall:
            cross += 1
    overlay = sum(1 for el in body if (el.raw or {}).get('allowOverlap'))
    crop = 0.0
    if Image is not None:
        # **Every image, including the ones `body` filters out.**
        #
        # `body` drops anything that bleeds and covers the canvas, because that is the page
        # ground for the purposes of `edge` and `cross`. But a cover made of one full-bleed
        # photograph *is* that shape — so its crop was never measured, and it reported
        # `crop 0.0` while the engine had actually thrown away 44% of the frame to cover-fit
        # a 1024x1024 source into 1280x720. The skill tells the author that 0.00 means "the
        # photo was just put into a box", so the reading said the exact opposite of the
        # truth on the most aggressive page in the deck.
        for el in elements:
            if el.kind != 'image':
                continue
            src = (el.raw or {}).get('_resolved_src')
            if not src:
                continue
            try:
                with Image.open(src) as handle:
                    sw, sh = handle.size
            except Exception:                          # noqa: BLE001
                continue
            if not sw or not sh or not el.w or not el.h:
                continue
            scale = max(el.w / sw, el.h / sh)
            visible = (el.w / scale) * (el.h / scale) / float(sw * sh)
            crop = max(crop, round(1.0 - visible, 3))
    frame = any(is_hairline(el) and el.y >= CANVAS_H - 140 for el in body)
    return {'edge': edge, 'cross': cross, 'overlay': overlay,
            'crop': round(crop, 3), 'frame': frame}


_FINDING_LIMIT = 40


def _contrast_unverified(report):
    """How many text layers have no measured contrast, and on which pages.

    `_contrast_from_declared` already computes this (`audit.metrics.contrastUnverifiedCount`)
    and it already reaches `pages[].metrics` — but the *tool* payload carried no `metrics`,
    so the one field whose whole purpose is "silence is not health" never reached the model.
    A page that could not be measured and a page that measured clean looked identical.

    Reporting it as a count plus the page names is the smallest honest fix: the numbers are
    already there, and a caller who wants the rest can read `reportPath`.
    """
    pages = report.get('pages') or []
    layers = 0
    affected = []
    for page in pages:
        metrics = page.get('metrics') or {}
        count = metrics.get('contrastUnverifiedCount')
        if metrics.get('contrastUnverified'):
            affected.append(page.get('page'))
        if isinstance(count, int):
            layers += count
    return {'layers': layers, 'pages': affected}


def _findings_block(findings, limit=_FINDING_LIMIT):
    """The findings a caller gets, **plus how many it did not get.**

    Two call sites used to end with `report['findings'][:40]` and say nothing about the
    cut. A page with 723 findings arrived as 40: the model saw a fraction of the problem
    and no reason to suspect the rest existed. The `truncate()` helper next to `emit`
    has done this properly for stderr for years; findings never got the treatment.

    `counts` stays the full tally, so the numbers were never wrong — only the list was,
    and silence made it read as complete. This returns the page of findings and the
    arithmetic of what was held back, in the same object, so a caller cannot print the
    list without having the total in hand.
    """
    shown = [{'code': f['code'], 'severity': f['severity'], 'page': f['page'],
              'message': f['message'], 'fix': f.get('fix', '')}
             for f in findings[:limit]]
    return {
        'findings': shown,
        'findingsShown': len(shown),
        'findingsTotal': len(findings),
        'findingsOmitted': max(0, len(findings) - limit),
    }


def _anchor_grid(page):
    """Where this page's text actually starts, as a distribution — never as a target.

    **This replaces a reading I built wrong an hour ago.** The first version returned a
    count and set the sample deck's median beside it: "3 格（样张 6）". That is a template
    generator wearing a reading's clothes. The sample's 6 is the median of
    `[20, 16, 11, 6, 5, 4, 3]` — a data page carrying twenty label positions and a cover
    carrying three. Six is the average of "content-dense" and "composed", so aiming at it
    asks a cover to scatter six left edges, which is the one thing a cover should not do.
    A number derived from 288 layers is not a spec; it is one deck's arithmetic.

    So this reports the shape and stops: `[[x, how many text layers start there], …]`
    sorted by x. High is not good and low is not bad — a magazine column and a left-aligned
    poster both come out as a single pair. What an author can read here is the one thing
    that is not a matter of taste: *whether everything on this page starts on the same
    line*. That is a fact about the drawing, not a score for it.

    **No aggregate is published, deliberately.** An aggregate is what gets optimised: shown
    "median 3 · sample 6", a model moves elements until the number reads six, and the page
    is worse for having been tuned to a statistic. The same reason this engine has no score.
    """
    starts = {}
    for element in page.elements:
        if element.kind not in ('text', 'number') or float(element.w or 0) <= 0:
            continue
        x = round(float(element.x))
        starts[x] = starts.get(x, 0) + 1
    return [[x, starts[x]] for x in sorted(starts)] or None


def _force(spec, rendered_pages):
    """The impact numbers, so "is this page loud enough" is a reading and not a mood.

    The skill states five targets (lead, type_steps, bleed, ink, air). Until now the tool
    reported none of them, so the skill had to tell the model to judge them by looking —
    which made the central claim of the split ("the plugin verifies what the skill aims at")
    false. This is that missing half.

    Definitions, each fixed here and nowhere else:

    - `lead`       largest *font size* on the page ÷ canvas height. One number per page: how
                   big the biggest single line is. Read against the type block height, a
                   three-line cover at 20% is already 60% of the frame; the single-line
                   reading is the one that ports between a one-line and a three-line page.
    - `typeSteps`  how many distinct settled font sizes the page actually draws.
    - `bleed`      whether any element reaches or crosses the canvas edge (`visual.v6_bleed`).
    - `ink`        share of the rendered page that is not background (`visual.page_metrics`,
                   measured on the PNG — a spec can be arithmetically perfect and render grey).
    - `air`        longest empty horizontal band ÷ canvas height, same pixel measurement. A
                   page with a declared ground scores 0 here by construction, which is correct:
                   air is the reading for pages that do *not* paint a ground.

    All five come from code that already existed (`visual`); nothing is estimated, and no
    target is applied — the thresholds live in the skill, so there is one place to change
    them.
    """
    from pptc import visual
    from pptc.common import CANVAS_H

    def text_sizes(page):
        sizes = []
        for element in page.elements:
            if element.kind != 'text':
                continue
            value = element.raw.get('size')
            try:
                value = float(value)
            except (TypeError, ValueError):
                continue
            if value > 0:
                sizes.append(value)
        return sorted(set(sizes))

    rows = []
    for page in spec.pages:
        label = page.label()
        sizes = text_sizes(page)
        lead = (max(sizes) / CANVAS_H) if sizes else 0.0
        png = rendered_pages.get(label)
        ink = air = None
        if png:
            try:
                measured = visual.page_metrics(png)
                ink = round(float(measured.get('ink') or 0.0), 4)
                air = round(float(measured.get('deadBand') or 0.0), 4)
            except Exception:                      # noqa: BLE001 — a metric that cannot run
                ink = air = None                   # is reported as absent, never as zero
        try:
            bleeding = bool(visual.v6_bleed(page).get('bleed'))
        except Exception:                          # noqa: BLE001
            bleeding = False
        counts = _page_counts(page)
        row = {
            'page': label,
            'role': page.role,
            'lead': round(lead, 4),
            'typeSteps': len(sizes),
            'bleed': bleeding,
            'ink': ink,
            'air': air,
            'layers': counts['layers'],
            'decisions': counts['decisions'],
            'colors': counts['colors'],
            'typeSpan': round(max(sizes) / min(sizes), 2) if len(sizes) >= 2 and min(sizes) > 0 else 1.0,
            'bold': _bold(page, spec),
        }
        row['anchorGrid'] = _anchor_grid(page)
        # **No sample reference of any kind: not per page, not per deck.**
        #
        # This used to set `row['ref']` to the sample's page for the same role, plus
        # `refRole` / `refBorrowed` when the role did not exist and a near one was lent.
        # Seventeen roles means *every* page gets a matching sample page, so the payload
        # said, page by page, "here is what this one is supposed to look like" — and the
        # skill told the model to lay them side by side before editing. A page with a
        # reference beside it converges on the reference; that is what references are for.
        #
        # `refSpec` / `refPages` outlived that and are gone too. They were the last two
        # strings pointing at the sample from inside the tool, and "here is where the good
        # one is" is the same instruction in a quieter voice. The sample is *structurally*
        # correct, not *good*: it has composition decisions, an anchor grid and a figure
        # grammar, and it looks merely decent. Showing a model something structurally
        # correct teaches it that structurally correct is the target — which is a worse
        # lesson than copying a beautiful page, because it settles.
        #
        # The sample file stays in the package as `_gate_example`'s fixture: a fixed input
        # the engine must keep reproducing without regressing. That is a test, not a taste
        # reference, and nothing about it is addressed to the model writing a deck.
        rows.append(row)

    def median(values):
        values = sorted(v for v in values if v is not None)
        if not values:
            return None
        middle = len(values) // 2
        if len(values) % 2:
            return round(values[middle], 4)
        return round((values[middle - 1] + values[middle]) / 2, 4)

    # **一个缺失，一种说法。** `inkMean` 走 `median()`，没有像素时返回 `None`；而
    # `airMax` 原来的 `default=0.0` 在同一个没有像素的返回体里写着 0.0。同一件事
    # ——「air 没量到」——两个字段两套说法：一个说"不知道"，一个说"量了，是零空白"。
    # 后者会被读成一张密不透风的版面，而那恰恰是最不该猜的一头。
    air_values = [page['air'] for page in rows if page['air'] is not None]
    return {
        'deck': {
            'pages': len(rows),
            'leadMedian': median(page['lead'] for page in rows),
            'leadMax': round(max((page['lead'] for page in rows), default=0.0), 4),
            'typeStepsMedian': median(page['typeSteps'] for page in rows),
            'bleedPages': sum(1 for page in rows if page['bleed']),
            'inkMean': median(page['ink'] for page in rows),
            'airMax': round(max(air_values), 4) if air_values else None,
            'layersTotal': sum(page['layers'] for page in rows),
            'decisionsTotal': sum(page['decisions'] for page in rows),
            'decisionsMedian': median(page['decisions'] for page in rows),
            # **The one reading that measures nerve in type, and it is a deck reading.**
            # `leadMax` says "the biggest thing is big"; `typeSpanMax` says "the smallest
            # thing is allowed to be tiny" — a page at 200pt over a 16pt footnote is 12.5x,
            # and no amount of adding bigger headlines gets it to 20x. Measured over three
            # decks: the hand-made seven-page sample 1/7 pages at or above 20x (30x), a
            # twelve-page deck written from the sample 1/12 (27x), and a deck written in a
            # closed room 0/11 (12.5x). It is reported per page as `pages[i].typeSpan` and
            # aggregated here as the maximum, because a per-page threshold would fail six of
            # the seven hand-made pages.
            'typeSpanMax': round(max((page['typeSpan'] for page in rows), default=0.0), 2),
            # 册级只给一条底线，不给分数：哪几页一处险都没冒。
            'boldPages': sum(1 for page in rows
                             if page['bold']['edge'] or page['bold']['cross']
                             or page['bold']['overlay'] or page['bold']['crop'] >= 0.15),
            'boldZero': [page['page'] for page in rows
                         if not (page['bold']['edge'] or page['bold']['cross']
                                 or page['bold']['overlay'] or page['bold']['crop'] >= 0.15)],
            # **No anchor aggregate, and no sample path — on purpose.**
            # An earlier version put `anchorMedian` and `refAnchors: 6` here, then
            # `refSpec` / `refPages`. The sample's 6 is the median of [20,16,11,6,5,4,3],
            # i.e. "data page" averaged with "cover": publishing it as a reference asks every
            # page to reach it. The path was the same instruction in a quieter voice. The
            # distribution is per page in `pages[i].anchorGrid`; there is nothing here to
            # point at.
        },
        'pages': rows,
        'units': 'lead/air/ink are shares of the frame; typeSteps is a count; '
                 'bleed is a per-page boolean',
    }


def resolve_ops_spec(spec_path: str) -> tuple[str, str]:
    """**已关闭（2026-12-02）。** `slides[].ops` 这条路不再解析。

    `opres.py` 和 `geo.py` 已从包里删除，因为这条路产出的版面结构性地差：它的输入只有
    "关系 + 六种动作"，输出必然是等宽、等距、对齐的坐标。**模板化不是它写坏了，是它的
    输入里没有"这一页唯一的那一个动作"这个变量。** 作者当年把 `reading-club-ops` 重写成
    `reading-club-layers` 就是这个判断——不是调参数，是重做。

    这个函数留在原处只做一件事：**给还在用 ops 的旧稿一句能看懂的错**，而不是
    `ModuleNotFoundError: No module named 'pptc.opres'`。

    为什么仍然读一遍文件：ops 稿在 `load_spec` 阶段就会撞上
    `a page needs at least one element`，那条错误说的是症状，不说原因。这里说原因。
    """
    try:
        with open(spec_path, encoding='utf-8') as handle:
            raw = json.load(handle)
    except (OSError, ValueError):
        return spec_path, ''  # 交给 load_spec 去报它自己的错，读不出来不在这里假装
    slides = raw.get('slides') or []
    if any(isinstance(slide, dict) and slide.get('ops') for slide in slides):
        fail('this spec uses slides[].ops, and that path was removed',
             'ops 稿请改写成 slides[].layers（坐标自己写）。'
             '这条路在 2026-12-02 关闭：引擎替作者算坐标，算出来的版面必然是等宽等距的，'
             '而那正是这个插件要防的东西。')
    return spec_path, ''


def cmd_check(payload):
    """几何预检：compose 会报的那些错，去掉一切需要像素的部分。

    不建 pptx、不调 PowerPoint、不写 PNG——7 页的稿子一秒钟内回话。所有判据都是
    spec 上的算术（行盒、越界、叠印、穿字、出血声明、条形比例、对比度声明），
    所以改一行 JSON 就能查一次；只有几何已经干净了，才值得花 70 秒去渲染。
    """

    from pptc.scene import load_spec, SpecError
    from pptc.audit import audit as run_audit

    spec_path = payload.get('specPath')
    if not spec_path or not os.path.exists(spec_path):
        fail(f'spec not found: {spec_path}')
    resolved_path = ''
    if payload.get('resolveOps', True):
        spec_path, resolved_path = resolve_ops_spec(spec_path)
    try:
        spec = load_spec(spec_path)
    except SpecError as error:
        fail('spec is invalid', '\n'.join(error.problems))

    # **The claims are checked here too, and here is where they matter most.** `check` is
    # what an author runs after every edit, before spending a render; a claim that is not
    # true yet is cheapest to fix at this point. `rendered_pages` is empty, so the pixel
    # readings in `force` are `None` — the claim check reads only geometry and type, which
    # is exactly what is available this early.
    report = run_audit(spec, deck_checks=[_stake_check])
    emit({
        'checked': True,
        'resolvedPath': resolved_path or None,
        'slideCount': len(spec.pages),
        # ink / air answer from pixels, so they stay null here rather than guessed
        'force': _force(spec, {}),
        'audit': {
            'verdict': report['verdict'],
            'visualReview': report['visualReview'],
            'regenerate': report['regenerate'],
            'counts': report['counts'],
            **_findings_block(report['findings']),
            'contrastUnverified': _contrast_unverified(report),
        },
        'note': 'geometry + declared contrast; ink, air and pixel contrast were not measured',
        # Same two fields compose returns, because `check` is where an author iterates:
        # a claim that is already wrong costs nothing to fix now and a render to discover
        # later. `entranceUnchecked` is always empty here — nothing was built, so nothing
        # could have been dropped — but it is included so the shape of the payload does not
        # change between the two verbs.
        'intent': _intent_summary(spec),
        'entranceUnchecked': [],
    })


def cmd_compose(payload):
    from pptc import build as build_deck, render as render_deck
    from pptc.scene import load_spec, SpecError
    from pptc.audit import audit, write_report
    # `preserve` 只在 spec 带 content 图时才需要；v2 的 spec 不带，
    # 所以这里不许无条件导入——否则删掉 preserve.py 会让整个 compose 起不来。

    spec_path = payload.get('specPath')
    if not spec_path or not os.path.exists(spec_path):
        fail(f'spec not found: {spec_path}')
    resolved_path = ''
    if payload.get('resolveOps', True):
        spec_path, resolved_path = resolve_ops_spec(spec_path)
    try:
        spec = load_spec(spec_path)
    except SpecError as error:
        fail('spec is invalid', '\n'.join(error.problems))

    paths = deck_paths(spec_path)
    out_dir = payload.get('outDir') or paths['out']
    os.makedirs(out_dir, exist_ok=True)
    pptx_path = os.path.join(out_dir, 'deck.pptx')

    try:
        built = build_deck(spec, pptx_path)
    except Exception as error:
        fail(f'build failed: {error}', traceback.format_exc(limit=6))

    rendered_pages = {}
    render_result = None
    render_note = ''
    try:
        render_result = render_deck(pptx_path, os.path.join(out_dir, 'render'),
                                    width=int(payload.get('width') or 1600))
        for index, page_path in enumerate(render_result.pages):
            if index < len(spec.pages):
                rendered_pages[spec.pages[index].label()] = page_path
    except Exception as error:
        render_note = f'render failed, pixel checks skipped: {error}'

    report = audit(spec, render_result, rendered_pages, deck_checks=[_stake_check])
    report_path = os.path.join(out_dir, 'audit-report.json')
    write_report(report, report_path)

    # `preserve`（内容保真）与 `pptc/preserve.py` 一起在 P3 删除：v2 的 spec 不带
    # `deck.content`，这条分支一次也跑不到；而它 import 的模块已不存在，一旦有人
    # 真写了 `deck.content`，会以 ImportError 炸掉整个 compose（`except ContentError`
    # 兜不住）。死代码写得像活的一样，比没有更危险。
    result = {
        'pptxPath': os.path.abspath(pptx_path),
        'resolvedPath': resolved_path or None,
        'slideCount': len(built['slides']),
        'renderer': render_result.renderer if render_result else 'none',
        'pages': [os.path.abspath(p) for p in (render_result.pages if render_result else [])],
        'contactSheet': os.path.abspath(render_result.contact_sheet)
        if render_result and render_result.contact_sheet else '',
        'reportPath': os.path.abspath(report_path),
        'force': _force(spec, rendered_pages),
        # Declared but unplayable entrances. Empty on a clean deck, so it usually prints
        # nothing; non-empty means an author wrote `enter` on a layer the engine could
        # not time, and would otherwise never find out.
        'entranceUnchecked': _entrance_unchecked(spec),
        # What the deck claimed. `stake.summary()` had zero call sites for a day: the
        # author wrote `deck.intent` and then, apart from per-claim findings, could not
        # see what they had committed to. Echoed here so the claims travel with the
        # report the same way the readings do.
        'intent': _intent_summary(spec),
        'audit': {
            'verdict': report['verdict'],
            'visualReview': report['visualReview'],
            'regenerate': report['regenerate'],
            'counts': report['counts'],
            **_findings_block(report['findings']),
            'contrastUnverified': _contrast_unverified(report),
        },
        'note': render_note or None,
    }
    emit(result)


def _figure_blocks(node) -> list[dict]:
    """Every `kind: figure` block in a composition, wherever it is nested.

    A figure may sit directly in a band, inside a region, under a `row`, or inside a
    `stack`; the composition is a tree and the blocks are its leaves. Walking it is the
    only way to find them all without a second copy of the block vocabulary.
    """
    out: list[dict] = []
    if isinstance(node, dict):
        if str(node.get('kind') or '').strip().lower() == 'figure':
            out.append(node)
        for value in node.values():
            out.extend(_figure_blocks(value))
    elif isinstance(node, list):
        for item in node:
            out.extend(_figure_blocks(item))
    return out


def cmd_families(_payload):
    from pptc.measure import available_families
    emit({'families': available_families()})


# -------------------------------------------------------- art direction ----

# -------------------------------------------------------- content pipeline --

COMMANDS = {
    'check': cmd_check,
    'build': cmd_build,
    'render': cmd_render,
    'audit': cmd_audit,
    'families': cmd_families,
    'compose': cmd_compose,
}


def read_payload():
    """Read the JSON request from stdin, tolerating the platform's encoding.

    DSH's Node half writes UTF-8, but a hand-run invocation from PowerShell pipes
    its own ANSI/UTF-16 bytes, which would otherwise arrive as lone surrogates and
    corrupt every CJK title. Decode from bytes and try the encodings in order.
    """
    raw_bytes = sys.stdin.buffer.read()
    if not raw_bytes.strip():
        return {}
    for encoding in ('utf-8-sig', 'utf-8', 'utf-16', 'gb18030', 'cp936'):
        try:
            text = raw_bytes.decode(encoding)
        except (UnicodeDecodeError, UnicodeError):
            continue
        if '\ufffd' in text or '\ud800' <= max(text, default='\0') <= '\udfff':
            continue
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            continue
    fail('payload could not be decoded as JSON (tried utf-8, utf-16, gb18030)')


def main(argv):
    if len(argv) < 2:
        fail(f'usage: runner.py <{"|".join(COMMANDS)}>')
    command = argv[1]
    handler = COMMANDS.get(command)
    if handler is None:
        fail(f'unknown command "{command}" (one of {sorted(COMMANDS)})')

    payload = read_payload()

    try:
        handler(payload)
    except SystemExit:
        raise
    except Exception as error:
        fail(f'{command} failed: {error}', traceback.format_exc(limit=8))


if __name__ == '__main__':
    main(sys.argv)
