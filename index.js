/**
 * dsh-ppt-creative — Host half.
 *
 * **One tool and one skill.** The tool is the instrument: it takes a deck spec, builds native
 * editable PPTX, renders every page to an image, audits the result and hands back the findings.
 * The skill is the direction: what a page is for, which devices carry impact, what not to do.
 *
 * Everything else this plugin once registered — scaffold, read, brief, art, propose, build,
 * render, audit, preserve, consistency, creativity, image — was a step the model or the host
 * already owns. `compose` is the only verb whose output nobody else can produce, so it is the
 * only one on the tool surface. The engine keeps every verb; `engine/runner.py` still answers
 * them, and the plugin's own checks call them directly.
 *
 * The split is deliberate: JavaScript owns the DSH surface (tool schema, paths, process
 * lifetime, error reporting) and the skill registration; Python owns the design work (type
 * metrics, composition, DrawingML, rendering, audit). Neither half re-implements the other.
 */

import { spawn } from 'node:child_process'
import { appendFileSync, existsSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import { basename, dirname, isAbsolute, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { homedir, tmpdir } from 'node:os'

const HERE = dirname(fileURLToPath(import.meta.url))
const ENGINE_DIR = join(HERE, 'engine')
const RUNNER = join(ENGINE_DIR, 'runner.py')

/**
 * Where the activation trace goes.
 *
 * **Why this exists at all.** After the plugin was enabled, `include:dsh-ppt-creative` showed
 * `enabled: true / fiberPhase: active` in the running graph, its skill reached the model's
 * catalog, and `ppt_deck` was still absent from the tool list. So the module loads and
 * something inside the tool branch does not complete — and a Cordis `effect` that throws is
 * silent from the outside. `scripts/_toolcheck.mjs` proves `toolDefinitions()` builds a valid
 * definition, so the failure is in `register`/`effect`, not in the schema. This line-by-line
 * trace is what tells the two apart on the next start.
 */
const LOAD_LOG = process.env.DSH_PPT_LOAD_LOG
  || join(process.env.DSH_HOME || join(homedir(), '.dsh'), 'ppt-plugin-load.log')

function trace(message) {
  // `process.argv[1]` distinguishes the real host from the plugin's own checks: the gate and
  // the probes run under plain `node scripts/…mjs`, the host runs under the Electron binary.
  // Without it the log mixes both and tells you nothing about which one failed.
  const who = basename(process.argv[1] || 'host')
  const line = `${new Date().toISOString()} [${who}] ${message}\n`
  try {
    appendFileSync(LOAD_LOG, line)
  } catch {
    try { appendFileSync(join(tmpdir(), 'ppt-plugin-load.log'), line) } catch { /* nowhere left */ }
  }
}


/** Python interpreters to try, in order, before falling back to PATH. */
function pythonCandidates() {
  const list = []
  if (process.env.DSH_PYTHON) list.push(process.env.DSH_PYTHON)
  if (process.env.DSH_RUNTIME_PYTHON) list.push(process.env.DSH_RUNTIME_PYTHON)
  const home = process.env.DSH_HOME
  const variants = ['dsh-primary-runtime', 'dsh-runtime']
  if (home) {
    for (const variant of variants) {
      const base = join(home, 'dsh-runtimes', variant, 'dependencies', 'python')
      list.push(join(base, 'python.exe'), join(base, 'bin', 'python3'), join(base, 'bin', 'python'))
    }
  }
  if (process.platform === 'win32') {
    list.push('py', 'python.exe', 'python')
  } else {
    list.push('python3', 'python')
  }
  return list
}

let cachedPython

function resolvePython() {
  if (cachedPython !== undefined) return cachedPython
  for (const candidate of pythonCandidates()) {
    if (candidate.includes('/') || candidate.includes('\\')) {
      if (existsSync(candidate)) {
        cachedPython = candidate
        return candidate
      }
    }
  }
  // bare command names are resolved by the OS when spawned
  cachedPython = pythonCandidates().find((value) => !value.includes('/') && !value.includes('\\')) ?? 'python'
  return cachedPython
}

/**
 * Run one engine command.
 * @param {string} command engine verb, e.g. "compose"
 * @param {object} payload command arguments
 * @param {number} timeoutMs
 */
function runEngine(command, payload, timeoutMs = 600_000, signal) {
  return new Promise((resolvePromise, rejectPromise) => {
    const python = resolvePython()
    const child = spawn(python, [RUNNER, command], {
      cwd: HERE,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
      windowsHide: true,
    })

    let stdout = ''
    let stderr = ''
    const timer = setTimeout(() => {
      child.kill()
      rejectPromise(new Error(`engine command "${command}" exceeded ${Math.round(timeoutMs / 1000)}s`))
    }, timeoutMs)

    const abort = () => {
      child.kill()
      cleanup()
      rejectPromise(new Error('cancelled'))
    }
    if (signal) {
      if (signal.aborted) {
        abort()
        return
      }
      signal.addEventListener('abort', abort, { once: true })
    }

    function cleanup() {
      clearTimeout(timer)
      if (signal) signal.removeEventListener('abort', abort)
    }

    child.stdout.setEncoding('utf8')
    child.stderr.setEncoding('utf8')
    child.stdout.on('data', (chunk) => { stdout += chunk })
    child.stderr.on('data', (chunk) => { stderr += chunk })

    child.on('error', (error) => {
      cleanup()
      rejectPromise(new Error(
        `could not start Python (${python}): ${error.message}. `
        + 'dsh-ppt-creative needs Python 3.10+ with python-pptx and Pillow.',
      ))
    })

    child.on('close', (code) => {
      cleanup()
      const marker = '__PPTC_RESULT__'
      const index = stdout.lastIndexOf(marker)
      if (index === -1) {
        rejectPromise(new Error(
          `engine "${command}" produced no result (exit ${code}).\n`
          + `${truncate(stderr || stdout, 2000)}`,
        ))
        return
      }
      const raw = stdout.slice(index + marker.length).trim()
      let parsed
      try {
        parsed = JSON.parse(raw)
      } catch (error) {
        rejectPromise(new Error(`engine "${command}" returned malformed JSON: ${error.message}`))
        return
      }
      if (parsed.ok === false) {
        rejectPromise(new Error(`${parsed.error ?? 'engine error'}`
          + (parsed.detail ? `\n${truncate(parsed.detail, 2000)}` : '')))
        return
      }
      resolvePromise(parsed.data ?? parsed)
    })

    child.stdin.end(JSON.stringify(payload ?? {}), 'utf8')
  })
}

function truncate(text, limit) {
  const value = String(text ?? '')
  return value.length <= limit ? value : `${value.slice(0, limit)}\n… (${value.length - limit} more characters)`
}

function absolute(path, cwd) {
  if (!path) return path
  return isAbsolute(path) ? path : resolve(cwd ?? process.cwd(), path)
}

function textBlocks(text) {
  return [{ type: 'text', text }]
}

/* --------------------------------------------------------------- previews -- */

/** The registration context, kept only so optional services can be reached at call time. */
let hostCtx = null

/**
 * Whether the calling route can look at an image at all. Returns null when it can,
 * otherwise a one-line reason. A text-only route must be told so, never quietly
 * handed a picture it cannot see.
 */
async function imageRouteRefusal(ctx, exec) {
  const llm = ctx?.get?.('llm')
  if (typeof llm?.resolveModelInfo !== 'function') return 'no llm service is mounted, so the route is unknown'
  const provider = exec?.agent?.options?.provider
  const model = exec?.agent?.options?.model
  if (provider === undefined || model === undefined) return 'the calling route is unknown'
  try {
    const info = await llm.resolveModelInfo(provider, model, exec?.signal)
    if (!info?.inputModalities?.includes('image')) {
      return `model "${model}" does not declare image input, so the pages stay as paths`
    }
  } catch (error) {
    return `the calling route could not be resolved: ${error.message}`
  }
  return null
}

/** Commit one PNG through the attachment store; the returned reference is what an image block carries. */
async function savePreview(ctx, filePath) {
  const attachments = ctx?.get?.('attachments')
  if (typeof attachments?.saveImage !== 'function') throw new Error('no attachment service is mounted')
  const data = await readFile(filePath)
  const cap = attachments.imageLimits?.maxImageBytes
  if (cap !== undefined && data.length > cap) {
    throw new Error(`${data.length} bytes exceeds the store limit of ${cap}; render at a smaller width`)
  }
  const ref = await attachments.saveImage({ data, mediaType: 'image/png', name: basename(filePath) })
  return {
    attachmentId: ref.attachmentId,
    mediaType: ref.mediaType ?? 'image/png',
    bytes: ref.bytes ?? data.length,
    width: ref.width,
    height: ref.height,
    ...(ref.name === undefined ? {} : { name: ref.name }),
  }
}

/* ------------------------------------------------------------------- tool -- */

const DECK_TOOL = {
  name: 'ppt_deck',
  description:
    'Build a presentation from a deck spec and return what it actually looks like: the .pptx, '
    + 'one PNG per page, a contact sheet, and an audit naming the pages a reader would find weak. '
    + 'Every page becomes native editable PowerPoint objects — text stays text, shapes stay shapes. '
    + 'The spec is geometry you choose, not a template you pick: read the ppt-deck skill for the DSL '
    + 'and the house rules, then iterate by editing the spec and calling again until the page images '
    + 'hold up.',
  parameters: {
    type: 'object',
    additionalProperties: false,
    required: ['specPath'],
    properties: {
      specPath: {
        type: 'string',
        description: 'Path to the deck spec JSON. The canvas is 1280×720 design px; see the ppt-deck skill.',
      },
      outDir: { type: 'string', description: 'Output folder. Defaults to <spec dir>/out.' },
      width: { type: 'integer', description: 'Rendered page raster width in pixels. Default 1600.' },
      check: {
        type: 'boolean',
        description: 'Geometry pre-flight only: report the same findings compose would, '
          + 'without building the PPTX or rendering. Sub-second, so call it after every '
          + 'edit; render only once the geometry is clean. Returns checked:true and no pages.',
      },
      images: {
        type: 'string',
        enum: ['contact', 'none'],
        description: 'Which renderings come back as images beside the numbers. "contact" '
          + '(default) returns the contact sheet so the caller can look at its own pages; '
          + '"none" returns paths only. **Nothing here points at the sample deck** — no image, '
          + 'no path, no per-role pairing. An earlier version offered "contact+ref" (the '
          + 'sample\'s page for the same role, side by side) and then named the sample\'s paths '
          + 'in the payload; both were removed. Seventeen roles means every page has a '
          + 'matching sample page, and a page with a reference beside it gets aligned to the '
          + 'reference instead of composed. The sample is also only **structurally correct, '
          + 'not good**: showing it teaches that structure is the target, which is a lesson '
          + 'that settles. Compose from the rules, not from the sample.',
      },
    },
  },
  output: {
    schema: {
      type: 'object',
      additionalProperties: false,
      required: ['audit'],
      properties: {
        pptxPath: { type: 'string' },
        checked: { type: 'boolean' },
        slideCount: { type: 'integer' },
        resolvedPath: {
          type: 'string',
          description: 'Always absent. It used to hold the path of an ops→coordinates '
            + 'resolution; that path no longer exists and the field is kept only '
            + 'so old callers do not break reading it.',
        },
        renderer: { type: 'string' },
        pages: { type: 'array', items: { type: 'string' } },
        contactSheet: { type: 'string' },
        reportPath: { type: 'string' },
        previews: {
          type: 'array',
          items: { type: 'object', additionalProperties: true },
          description: 'Images attached to this result — the contact sheet of your own pages, '
            + 'never a sample page. '
            + 'Each carries attachmentId/mediaType/bytes/width/height. Images are billed on every '
            + 'later request until compaction.',
        },
        imageNote: {
          type: 'string',
          description: 'Why no preview was attached: no attachment service, a text-only model route, '
            + 'or an over-limit PNG. Absent when previews were attached or images="none" was asked for.',
        },
        note: {
          type: 'string',
          description: 'Engine-side warning, e.g. when the render failed and pixel checks were '
            + 'skipped. Absent when nothing went wrong.',
        },
        entranceUnchecked: {
          type: 'array',
          items: {
            type: 'object',
            additionalProperties: false,
            required: ['page', 'element'],
            properties: {
              page: { type: 'string' },
              element: { type: 'string' },
              why: { type: 'string' },
            },
          },
          description: 'Layers that declared `enter` and did NOT get an entrance. Empty on a '
            + 'clean deck. A layer inside a `group`/`data`, or a `spacer`, lands on the page '
            + 'without an addressable shape, so `p:timing` cannot reach it — the engine says '
            + 'so here instead of dropping the animation quietly. The fix is to move that '
            + 'layer out of the group, or write `enter` on the group as a whole.',
        },
        intent: {
          type: 'object',
          additionalProperties: true,
          description: 'What this deck claimed in `deck.intent`, echoed back verbatim. Empty '
            + 'when nothing was claimed. Read it beside the `stake-met` / `stake-unbacked` '
            + 'findings: the findings audit the claim, this is the claim.',
        },
        force: {
          type: 'object',
          additionalProperties: false,
          required: ['deck', 'pages'],
          properties: {
            deck: {
              type: 'object',
              additionalProperties: true,
              description: 'Deck summary: leadMedian, leadMax, typeStepsMedian, typeSpanMax, '
                + 'bleedPages, inkMean, airMax, plus layersTotal, decisionsTotal, '
                + 'decisionsMedian. '
                + 'decisions counts text + polygon/ellipse layers only: decorative rects can '
                + 'inflate layersTotal but never this column. Shares of the frame, measured on '
                + 'the rendered pages. boldPages / boldZero count pages that take any risk '
                + '(an element reaching an edge, a band crossing the frame, a declared overlay, '
                + 'a real image crop); they are readings, never a score — a page that is all '
                + 'zeroes is safe, correct and replaceable, and a deck wants at least two that '
                + 'are not. typeSpanMax is the largest type-to-type ratio on any one page: a '
                + 'page at 200pt over a 16pt footnote reads 12.5x. The skill suggests 20x on at '
                + 'least one page, and that suggestion is not a criterion either — a technical '
                + 'document that keeps its footnotes readable is not wrong to sit at 10x.',
            },
            pages: {
              type: 'array',
              items: { type: 'object', additionalProperties: true },
              description: 'Per page: lead, typeSteps, bleed, ink, air, layers, decisions, '
                + 'colors, bold, anchorGrid. '
                + 'ink/air are null when the render failed — absent, not zero. bold = '
                + '{edge, cross, overlay, crop, frame}: edges the hero element touches (0-4), '
                + 'bands spanning 60% of the frame, declared allowOverlap layers, the largest '
                + 'image crop share, and whether the page keeps a footer frame. anchorGrid = '
                + '[[x, howManyTextLayersStartThere], …] sorted by x: where this page\'s text '
                + 'starts, as a distribution. Deliberately not a count and never compared to '
                + 'the sample — a single number here would be optimised for, and a page tuned '
                + 'to reach a statistic is worse than the page it replaced.',
            },
            units: { type: 'string' },
          },
        },
        audit: {
          type: 'object',
          additionalProperties: false,
          required: ['verdict', 'counts'],
          properties: {
            verdict: { type: 'string' },
            visualReview: { type: 'string' },
            regenerate: {
              type: 'array', items: { type: 'string' },
              description: '不能交货、必须重画的页面。**只含 blocker**'
                + '（越界、溢字、打不开、说假话、墨和纸同值）。'
                + 'major/minor/info 是读数，不在此列——它们照报，但不构成重画理由。',
            },
            counts: {
              type: 'object',
              additionalProperties: false,
              required: ['pages', 'blocker', 'major', 'minor'],
              properties: {
                pages: { type: 'integer' },
                blocker: { type: 'integer' },
                major: { type: 'integer' },
                minor: { type: 'integer' },
                info: { type: 'integer' },
              },
            },
            findings: {
              type: 'array',
              items: {
                type: 'object',
                additionalProperties: false,
                required: ['code', 'severity', 'page', 'message'],
                properties: {
                  code: { type: 'string' },
                  severity: { type: 'string' },
                  page: { type: 'string' },
                  message: { type: 'string' },
                  fix: { type: 'string' },
                },
              },
            },
            findingsShown: {
              type: 'integer',
              description: 'How many findings are in `findings`.',
            },
            findingsTotal: {
              type: 'integer',
              description: 'How many findings the audit raised in total. `counts` is always '
                + 'this many; `findings` is capped at 40.',
            },
            findingsOmitted: {
              type: 'integer',
              description: 'How many findings were held back from `findings`. Greater than '
                + 'zero means the list you have is a page, not the whole audit — read '
                + '`counts` for the real size.',
            },
            contrastUnverified: {
              type: 'object',
              additionalProperties: false,
              required: ['layers', 'pages'],
              properties: {
                layers: { type: 'integer' },
                pages: { type: 'array', items: { type: 'string' } },
              },
              description: 'Text layers whose contrast could NOT be measured, and the pages '
                + 'they sit on. Not measured is not the same as fine: a page with no finding '
                + 'and a non-zero count here is a page nobody has checked. Usually means the '
                + 'text box crosses the frame edge or sits on nothing the audit can identify '
                + 'as a surface — declare `onFill`, or render and let the pixel pass read it.',
            },
          },
        },
      },
    },
    render: (_args, value) => [
      ...textBlocks([
      value.checked ? 'geometry check (no render)' : `<path>${value.pptxPath}</path>`,
      `slides: ${value.slideCount}   renderer: ${value.renderer ?? '— (check only, nothing rendered)'}`,
      value.contactSheet ? `contact sheet: ${value.contactSheet}` : '',
      value.reportPath ? `report: ${value.reportPath}` : '',
      value.force?.deck
        ? `force: lead 中位 ${value.force.deck.leadMedian} / 最大 ${value.force.deck.leadMax}`
          + ` · typeSteps 中位 ${value.force.deck.typeStepsMedian}`
          + ` · 字号跨度最大 ${value.force.deck.typeSpanMax ?? '未量'}×`
          + ` · bleed ${value.force.deck.bleedPages}/${value.force.deck.pages} 页`
          + ` · ink 中位 ${value.force.deck.inkMean ?? '未量'}`
          + ` · air 最大 ${value.force.deck.airMax ?? '未量'}`
        : '',
      value.force?.deck
        ? `胆量: ${value.force.deck.boldPages}/${value.force.deck.pages} 页有一处冒险`
          + (value.force.deck.boldZero?.length
            ? ` · 一处也没有：${value.force.deck.boldZero.join(', ')}`
            : ' · 每页都有')
        : '',
      // **The claim beside its own audit.** `stake-met` / `stake-unbacked` read as verdicts
      // about nothing unless the claim is on the same screen. Echoed, not restated: the
      // engine says what you wrote, never what you should have written.
      value.intent && Object.keys(value.intent).length
        ? `承诺: ${Object.entries(value.intent)
          .map(([key, claim]) => `${key}=${typeof claim === 'string' ? claim : JSON.stringify(claim)}`)
          .join(' · ')}`
        : '',
      // **An entrance that was declared and dropped is worse than one never written.**
      // The author believes the page builds itself; it does not, and nothing in the report
      // said so. `builder` has recorded these since the feature landed; this is the first
      // place the author can see the list.
      value.entranceUnchecked?.length
        ? `入场: ${value.entranceUnchecked.length} 层写了 enter 但没演出来 —— `
          + value.entranceUnchecked.slice(0, 4)
            .map((row) => `${row.page}/${row.element}`).join('、')
          + (value.entranceUnchecked.length > 4 ? ` …共 ${value.entranceUnchecked.length} 层` : '')
          + '（组内子层或没有独立形状的层，p:timing 指不到；把那一层移出组，或改写整组的 enter）'
        : '',
      // **One question, not a verdict.**
      //
      // The skill states a deck-level floor in prose: `boldPages` under 2 means "this deck
      // has no composition yet". It is not a criterion, and that is deliberate — a
      // criterion that charges for nerve turns nerve into a target, and this plugin exists
      // because the last generation optimised exactly such a target into a deck of
      // templates.
      //
      // The first version of this line was wrong in a way worth recording: it printed
      // `⚠ … 手册的册级底线是这个数 ≥2，现在还不成立`. It never entered `verdict`, so on
      // paper it could not be optimised — but a warning sign *is* an instruction, and the
      // skill says the opposite thing about the same number: "`boldPages` 不是越多越好。
      // 培训册子里一张表单不该有承重动作，那两页'没有胆'是对的。" A deck of forms should
      // read 0 here and be right. Printing "you failed the floor" to its author is the
      // defect the plugin exists to prevent, committed by the plugin.
      //
      // So this states the number, names where the floor is written, and asks a question
      // the author is the only one able to answer. It resolves nothing, which is the point.
      value.force?.deck && value.force.deck.pages >= 3
        ? (value.force.deck.boldPages < 2
          ? `      —— 手册里册级底线是这个数 ≥2；但表单类、清单类页面不冒险是对的，`
            + '先看体裁再问胆。这一行不进 verdict：要不要冒险是你的判断'
          : '')
        : '',
      // **The distribution, not a grade.** `[[x, n], …]` is where the page's text starts.
      // No total, no median, nothing to compare against the sample: a number next to
      // "sample 6" is a number a model will move elements to reach, and the page gets worse
      // for it. "Everything starts at 72" is a fact about the drawing; "should be 6" is a
      // template. The skill states an anchor-grid rule for high-stakes decks; this reading
      // lets an author see the grid without turning the sample into the target.
      ...(value.force?.pages ?? []).map((page) => {
        const grid = page.anchorGrid
        if (!Array.isArray(grid) || !grid.length) return ''
        const shown = grid.slice(0, 4).map(([x, n]) => `${x}×${n}`).join(' | ')
        const more = grid.length > 4 ? ` | …共 ${grid.length} 条` : ''
        return `  ${page.page} 左边界: ${shown}${more}`
      }),
      `audit: ${value.audit.verdict} — blocker ${value.audit.counts.blocker}, `
        + `major ${value.audit.counts.major}, minor ${value.audit.counts.minor}`
        + (value.audit.verdict === 'unreviewed'
          ? '  ← 没渲染，像素没看过：几何过了，可交付与否还没人下结论'
          : ''),
      value.audit.visualReview ? `visual: ${value.audit.visualReview}` : '',
      (value.audit.contrastUnverified?.layers ?? 0) > 0
        ? `对比度未验证: ${value.audit.contrastUnverified.layers} 个文字层`
          + `（${value.audit.contrastUnverified.pages.join(', ')}）`
          + ' —— 没量到不等于没问题，这几处要渲染后看'
        : '',
      value.note ? `note: ${value.note}` : '',
      value.audit.regenerate?.length ? `regenerate: ${value.audit.regenerate.join(', ')}` : '',
      ...(value.force?.pages ?? []).map((page) => `  ${page.page} (${page.role}) lead ${page.lead}`
        + ` · ${page.typeSteps} 级 · ${page.bleed ? 'bleed' : 'inset'} · ink ${page.ink} · air ${page.air}`
        + (page.bold
          ? ` · 胆 edge ${page.bold.edge} cross ${page.bold.cross}`
            + ` overlay ${page.bold.overlay} crop ${page.bold.crop}`
          : '')),
      ...(value.audit.findings ?? []).slice(0, 20).map((f) => `[${f.severity}] ${f.page} ${f.code}: ${f.message}`),
      (value.audit.findingsTotal ?? 0) > 20
        // **One sentence, one arithmetic.** The previous version said "只印了 20/767 … 另 747
        // 条没印（引擎只交出 40 条，727 条留在报告里）": five numbers where `40` is a subset
        // of `20`'s source rather than a peer of it, so nothing a reader could add up. State
        // the three facts that are actually disjoint: what the view prints, what the engine
        // handed over, what stayed in the report.
        ? `…本视图印前 20/${value.audit.findingsTotal} 条；`
          + `引擎交出 ${value.audit.findingsShown ?? '?'} 条，`
          + `另 ${value.audit.findingsOmitted ?? 0} 条只在 reportPath 的完整报告里`
        : '',
      value.imageNote ? `image: ${value.imageNote}` : '',
      ].filter(Boolean).join('\n')),
      ...(value.previews ?? []).map((preview) => ({ type: 'image', attachment: preview })),
    ],
    // `output` presenters must return lossless JSON — and after `withoutNulls` a check-only
    // result has no `pptxPath` at all, so reading it unconditionally produced
    // `{ path: undefined }` and the host rejected the whole tool result:
    //   "output.presentationMeta returned non-lossless JSON".
    presentationMeta: (_args, value) => (value.pptxPath ? { path: value.pptxPath } : {}),
  },
  presentCall() {
    return { card: 'generic', title: 'Compose and audit presentation', kind: 'other' }
  },
  async execute(args, exec) {
    // What the host hands a tool as `exec` has never been observed from inside this plugin —
    // it only mattered once a relative `specPath` resolved against the profile directory
    // instead of the session's working directory. One trace line answers it for good.
    trace(`execute · specPath=${args.specPath} · exec keys=[${exec ? Object.keys(exec).join(',') : 'none'}] · cwd=${exec?.cwd || '(none)'} · process.cwd()=${process.cwd()}`)
    const specPath = absolute(args.specPath, exec?.cwd ?? process.cwd())
    // **A relative `specPath` does not resolve against the session's working directory.** The
    // first real call resolved `实验4/deck.json` to `<profile dir>/实验4/deck.json`, because
    // `exec.cwd` is the host process's directory, not the workspace. Rather than guess at an
    // API for the workspace root, fail loudly and say what was tried — the trace line above
    // prints `exec`'s keys so the right source can be read from evidence next time.
    if (!existsSync(specPath)) {
      throw new Error(
        `spec not found: ${specPath}\n`
        + `  asked for: ${args.specPath}\n`
        + `  resolved against: ${exec?.cwd ? `exec.cwd = ${exec.cwd}` : `process.cwd() = ${process.cwd()}`}\n`
        + `  exec keys: ${exec ? Object.keys(exec).join(', ') || '(none)' : '(no exec)'}\n`
        + '  Pass an absolute specPath.',
      )
    }
    if (args.check) {
      const checked = await runEngine('check', { specPath }, 60_000, exec?.signal)
      return withoutNulls({ ...checked, previews: [], imageNote: null })
    }
    const value = await runEngine('compose', {
      specPath,
      outDir: args.outDir ? absolute(args.outDir, exec?.cwd ?? process.cwd()) : null,
      width: args.width ?? 1600,
    }, 1_200_000, exec?.signal)

    const mode = args.images ?? 'contact'
    if (mode === 'none') return withoutNulls({ ...value, previews: [], imageNote: null })

    const refusal = await imageRouteRefusal(hostCtx, exec)
    if (refusal) return withoutNulls({ ...value, previews: [], imageNote: refusal })

    const wanted = []
    if (value.contactSheet) wanted.push(value.contactSheet)

    const previews = []
    const notes = []
    for (const file of wanted) {
      try {
        previews.push(await savePreview(hostCtx, file))
      } catch (error) {
        notes.push(`${basename(file)}: ${error.message}`)
      }
    }
    return withoutNulls({ ...value, previews, imageNote: notes.length ? notes.join('; ') : null })
  },
}

/**
 * Drop the keys whose value is null before the result leaves the tool.
 *
 * **The host's JSON-schema validator has no nullable type.** `type: ['string', 'null']` is
 * rejected at registration — `assertSupportedJsonSchema` wants a single type string — so the
 * declaration said "nullable" while the schema language could only say "string". Three
 * rounds of experiments ran with a plugin whose tool never registered, and every one of them
 * replaced it with `python engine/runner.py compose` instead of asking why it was missing.
 *
 * The honest expression of "this key is not there" is to not send it, so the schema says
 * `string` and a null value removes the key. The presenters already test truthiness, and
 * `pptxPath` is only read on the non-check path, where it is always a real path.
 */
function withoutNulls(value) {
  const cleaned = { ...value }
  for (const key of ['pptxPath', 'resolvedPath', 'imageNote', 'note', 'reportPath']) {
    if (cleaned[key] === null || cleaned[key] === undefined) delete cleaned[key]
  }
  return cleaned
}

function toolDefinitions() {
  return [DECK_TOOL]
}

/* ------------------------------------------------------------------ skill -- */

const SKILL_NAME = 'ppt-deck'
const SKILL_BODY_URL = new URL('./assets/ppt-deck.md', import.meta.url)
const SKILL_RESOURCES = {
  kind: 'directory',
  path: fileURLToPath(new URL('./assets/', import.meta.url)),
}
const SKILL_DESCRIPTION =
  'Build a presentation that looks art-directed instead of templated. Covers the deck spec DSL '
  + '(1280×720 design px, hand-placed layers, visual DNA), the devices that carry visual impact, '
  + 'and the house rules that keep a page from collapsing into a template. Use whenever the user '
  + 'wants a deck, slides, PPT, PPTX, 幻灯片, 演示文稿, 汇报, or 路演 — especially when a white '
  + 'background, a centered title and equal card rows would be the wrong answer.'

const SKILL_CANDIDATE = {
  name: SKILL_NAME,
  description: SKILL_DESCRIPTION,
  invocation: { modelInvocable: true, userInvocable: true },
  provider: SKILL_NAME,
  source: 'bundled',
  resourceBase: SKILL_RESOURCES,
  // 600 is `BUNDLED_SKILL_RANK` from @deepseek-ai/dsh-skill: the packaged-provider rank, so a
  // skill the user writes in the workspace still wins a name collision against this one.
  rank: 600,
  locator: SKILL_BODY_URL,
}

const skillProvider = {
  name: SKILL_NAME,
  list: () => Promise.resolve([SKILL_CANDIDATE]),
  async get(_candidate) {
    return {
      name: SKILL_CANDIDATE.name,
      description: SKILL_CANDIDATE.description,
      invocation: SKILL_CANDIDATE.invocation,
      provider: SKILL_CANDIDATE.provider,
      source: SKILL_CANDIDATE.source,
      resourceBase: SKILL_RESOURCES,
      content: await readFile(SKILL_BODY_URL, 'utf8'),
    }
  },
}

/* ------------------------------------------------------------ activation -- */

export const inject = ['tools']

export function apply(ctx) {
  trace(`apply() entered · ctx.inject=${typeof ctx.inject}`)
  if (typeof ctx.inject !== 'function') {
    trace('apply(): no ctx.inject — returning')
    return
  }

  ctx.inject(['tools'], (toolCtx) => {
    hostCtx = toolCtx
    trace(`tools inject fired · register=${typeof toolCtx?.tools?.register} · effect=${typeof toolCtx?.effect}`)
    try {
      toolCtx.effect(() => {
        const disposers = []
        try {
          const definitions = toolDefinitions()
          trace(`toolDefinitions() -> ${definitions.length}`)
          for (const definition of definitions) {
            disposers.push(toolCtx.tools.register(definition))
            trace(`registered ${definition.name}`)
          }
        } catch (error) {
          trace(`REGISTER FAILED: ${(error && (error.stack || error.message)) || error}`)
          for (const dispose of disposers) {
            try { dispose() } catch { /* already gone */ }
          }
          throw error
        }
        return () => {
          for (const dispose of disposers) {
            try { dispose() } catch { /* already gone */ }
          }
        }
      }, 'dsh-ppt-creative: deck tool')
      trace('effect installed')
    } catch (error) {
      trace(`EFFECT THREW: ${(error && (error.stack || error.message)) || error}`)
    }
  })

  // The skill is optional: a composition without the skills service still gets the tool.
  ctx.inject(['skills'], (skillCtx) => {
    trace(`skills inject fired · registerProvider=${typeof skillCtx?.skills?.registerProvider}`)
    try {
      skillCtx.effect(
        () => skillCtx.skills.registerProvider(() => skillProvider),
        'dsh-ppt-creative: deck skill',
      )
      trace('skill provider installed')
    } catch (error) {
      trace(`SKILL THREW: ${(error && (error.stack || error.message)) || error}`)
    }
  })
}

/** Exported for the plugin's own checks; not part of the DSH contract. */
export const _internal = { runEngine, resolvePython, toolDefinitions, ENGINE_DIR,
                           skillProvider, SKILL_CANDIDATE }
