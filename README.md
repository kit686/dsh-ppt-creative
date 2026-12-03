# PPT Creative

**One tool, one skill, and one row in the sidebar.**

| | what it is |
| --- | --- |
| **`ppt_deck`** (tool) | The instrument. Takes a deck spec, builds a native editable `.pptx`, renders every page to a PNG plus a contact sheet, audits the result against the 93 design criteria its audit path can raise, and returns the findings with concrete fixes. |
| **`ppt-deck`** (skill) | The direction. The deck-spec DSL, the twelve-item forbidden list, the six decisions that must be answered before any coordinate is placed, four deck-level questions, and six closing self-checks. |
| **`ppt-creative`** (sidebar panel) | The way in. Neither of the two names above is guessable, and the package name `dsh-ppt-creative` appears in **neither** the tool list nor the skill catalog — asking a model to "call dsh-ppt-creative" finds nothing. The panel turns a written commission into the sentence that does reach the skill, and starts the session with it. |

## Starting a deck without knowing any of these names

The panel puts one row named **ppt-creative** in the left sidebar. Behind it is a single page:
write the commission, give the page count and (optionally) a photo folder — the **浏览** button
opens the host's own directory picker — then press **开始**. It opens a new session with a
prompt that names `ppt-deck` explicitly and carries four rules that keep a deck honest (check
the numbers first, answer the six questions before placing a coordinate, change one thing per
render, and settle the images before drawing — including looking up which image tool this DSH
installation actually has instead of waiting to be told).

Without a session API in the host it degrades to copying that sentence, so it never becomes a
dead button. Three checks cover the browser half, and they cover different things:

| check | what it proves |
| --- | --- |
| `node scripts/_clientcheck.mjs` | the registration contract — the panel id equals its `main` key, both slots come back through their disposer, the page renders with no workspace handle |
| `node scripts/_tokencheck.mjs` | every `var(--dsw-*)` the page asks for is really defined in the host theme |
| `node _panel-preview/build.mjs` then `shoot.mjs` | what it actually looks like: headless screenshots in both themes, the lowest contrast ratio on the page, and any token the theme cannot resolve |

The token check exists because a mistyped custom-property name does **not** fail: `var()` falls
back silently, so a wrong name looks almost right in light mode and can make the page unreadable
in dark mode. The preview harness is the only way to see the page without a session; what it
still cannot prove is that the sidebar row appears and that the button opens a session — those
two need the running app.

There is no slide library, no layout grid and no "pick a theme" step. The spec is
**geometry you choose**: every element carries its own `x y w h` on a 1280×720
canvas, so two decks built from the same DNA with different content cannot come
out looking the same.

## Install

```
dsh plugin add github:kit686/dsh-ppt-creative
```

The host reads the repository, packs it, and installs the result. That works because this
repository **is** the plugin body: it carries exactly the files that ship, and `npm pack` runs
here without any development tooling (`prepack` is inlined for that reason — it used to call a
script that does not ship).

Pin a release if you want a fixed version rather than a moving branch:

```
dsh plugin add github:kit686/dsh-ppt-creative#v2.2.0
```

Or install from a local checkout — the form to use when you want to *edit* the plugin:

```
dsh plugin add link:D:\path\to\dsh-ppt-creative
```

With `link:` the checkout **is** the installed plugin: edits to `index.js`, `engine/` and
`assets/` take effect on the next tool call; edits to `client.js` need a DSH restart (the web
client reads `package.json`'s `dsh.client` manifest once, at startup). Installed from GitHub
instead, the package is a snapshot copied into the profile — and either way the browser half is
served from the installed copy, not from your working tree.

Needs **Python 3.10+** with `python-pptx` and `Pillow`:

```
pip install -r requirements.txt
```

Rendering prefers Microsoft PowerPoint through COM (highest fidelity). Without
it the renderer falls back to LibreOffice plus a PDF rasteriser (`pypdfium2`,
`poppler` or `mutool`).

## Use

Ask for a deck. The model loads the `ppt-deck` skill, writes a spec, and calls
the tool; you get a `.pptx`, the page images and a list of what a reader would
find weak.

```
把这份材料做成 7 页，要那种一眼看不像是模板的。
```

### 一轮是怎么走的（五步，别跳第三步）

| | 谁做 | 做什么 | 拿回什么 |
|---|---|---|---|
| ① 输入 | 你 | 场合、讲还是发、内容、页数、图片 | 一份委托。**先核数**——委托里的数通常是错的，写委托的人不会知道 |
| ② 写 spec | 模型 | 只写 JSON：`deck.dna` + 每页的 `role` / `density` / `layers` | `deck.json` |
| ③ 几何预检 | 工具 | `ppt_deck` + `check: true`（1–3 秒，不出图） | `verdict`、逐条 finding、五组读数 |
| ④ 渲染并看 | 工具 + 模型的眼睛 | `ppt_deck` + `images: "contact"` | `.pptx`、逐页 PNG、contact sheet |
| ⑤ 改 | 模型 | **一次只改一件事**，然后回 ③ | 下一轮 |

**第三步不能跳。** `check` 抓的是几何层面的硬错（折行、压字、穿字、越界、占位符），一秒钟能拦住的东西，渲染完之后要靠眼睛找十分钟。而 `check` 永远给不出 `pass`——它没有像素。

**`pass` 只担保一件事**：几何与像素看得见的硬错都过了。它担保不了"内容对了"——册子上印着一个不成立的等号，判据看不见。那一关在册级第四问和收工自检里，只有你在做。

Or drive it directly:

```json
{ "specPath": "deck.json" }
```

To check the plugin itself — the contract, the skill provider, the assets it
ships, the engine's own internal coherence, and a real compose:

```
node scripts/check-registration.mjs          # fast
node scripts/check-registration.mjs --full   # also composes, when the fixtures are present
```

`--full` skips the two compose gates when the regression fixtures are archived out of the
workspace. It still checks registration, the schema, the shipped assets and **every
relative import inside `engine/`** — a module deleted while its call sites survive is a
`ModuleNotFoundError` waiting for a branch, and no test that has to reach the branch first
can see it.

## What the tool returns

```
<path>…deck.pptx</path>
slides: 7   renderer: powerpoint
contact sheet: …/render/contact-sheet.png
force: lead 中位 0.089 / 最大 0.861 · typeSteps 中位 4 · bleed 7/7 页 · ink 中位 0.135 · air 最大 0.123
audit: pass — blocker 0, major 0, minor 4
```

`blocker` findings must be fixed (text collisions, overflow, blank pages).
`major` findings should be (contrast, padding, distortion). The `template-*`,
`default-composition` and `timid-page` codes are **style** findings.

**There is no score, on purpose.** A number invites optimising the number: the
previous generation of this plugin graded its own output 100/100 and the result
was a deck of templates. What comes back is a reading per page and a verdict;
whether a page is any good is decided by looking at the page image, which is why
the skill's loop is *render → look → change one thing*.

## The spec

`{"deck": {…}, "slides": [ … ]}`. `deck.dna` carries the palette, background and
foreground roles, the font per role, and the type ladder; each slide carries a
`role` (17), a `density` class (`A` visual narrative / `B` argument / `C`
information / `D` complex explanation) and hand-placed `layers`.

A slide carries `layers`: absolute coordinates you write yourself, on a 1280×720 canvas.

**There used to be a second surface, `ops`, and it is gone.** You wrote relations
(`below` / `rightOf` / `col` / `measure` / `span`) and the engine solved the coordinates.
It was removed, and the reason matters more than the removal: **the solver's
input contains no variable for "the one gesture this page needs", so every page it produced
was equal-width and equal-gap by construction.** A page that has to be arranged is a page
nobody arranged. Specs that still carry `slides[].ops` get one sentence saying so instead
of a `ModuleNotFoundError`.

Nothing ships in `assets/` except the skill body. There used to be a `starter-deck.json`
parts list; it is archived out of the package. **`assets/` holds no composed page at all** —
seventeen roles meant every page of a new deck had a matching sample page, and a sample page
in the package is a sample page a model will find.

**The seven-page sample is not shipped, and this file does not say where it lives.** It
was the level the skill aims at, and it was also the thing every author aligned to:
seventeen roles meant every page of a new deck had a matching sample page, and a sample
page in the package is a sample page a model will find. It survives in the development
repository as the gate's regression fixture — one fixed input that must keep composing at
zero blockers — but that is a test, not a taste reference.

**Deliberately no path here.** An earlier version of this paragraph named the fixture's
location, and the first model to read it reported that it had noticed the name and chosen
not to open it. That is a courtesy, not a guarantee: naming the shelf makes the shelf
findable. If you work in this repository you will find it; a model installing the plugin
has nothing to find.

Fonts are **not** in the package. The engine reads whatever this machine has installed, and
also looks for a `fonts/` folder beside the package. Drop the files there, or install them
at the OS level; there is no bundled installer in this repository any more, because the
folder it lived in shipped 133 MB of typefaces the plugin never needed.

## Where images come from

**This plugin stores no API key, makes no network request, and has no image configuration.**
It does one thing: you give it a file path, it draws that file on the page.

Three **sources**, and zero built-in channels — the plugin stores no key, has no HTTP client
(`grep requests|urllib|httpx|socket engine/` returns nothing) and never fetches an image
itself. Every source ends the same way: **a file plus a path**.

1. **Your host's text-to-image tool — the default route, not the fallback.** "The plugin has
   no built-in generator" does not mean "this deck needs no pictures": the session you are
   sitting in almost certainly has one. The skill tells the model to look up *which* tool this
   installation actually has (by what it produces on disk, not by its name — `read_image` is
   named for images and only reads them) and to generate instead of waiting to be asked.
2. **You already have files** — camera, a client's drop, screenshots, CAD renders.
3. **Found online.** The doing is yours or your host's: get the **direct file link** (not a
   search results page), download it to disk, drop it in `img/` and write the path — from
   there it is identical to case 2. Two traps belong to this source specifically: a
   white-background stock photo (three of four edges bright) turns the page back into a
   template, and an image with no provenance line is a debt — copy the direct URL into
   `decisions.md` and print it in the page's source line.

**A deck with no pictures is legal, and often wrong.** Data pages, process pages and
single-claim pages are better without one. The test is not "does it look nicer with a
photo" but: **delete this image — does the page still stand?** If it does, the image was
decoration. If it does not, the page was carrying its weight with type size, which is what a
template looks like.

**If you already have an image API key: there is no field for it, and that is deliberate.**
The plugin has no configuration surface at all — `cordis.patch.yml` is nine lines that load
`index.js`, the only environment variables it reads are `DSH_PPT_LOAD_LOG`, `DSH_HOME`,
`DSH_PYTHON` and `DSH_RUNTIME_PYTHON` (where Python is, where to log), and the tool takes
five parameters: `specPath`, `outDir`, `width`, `check`, `images`. None of them is a key,
a model or an endpoint.

Binding to one image service would bind the plugin to that service's house style, its quota,
its moderation and its key storage. The only thing this plugin needs is **a file**.

So the key goes where it was always going to go — in your host's image tool, or in the
six lines of your own script:

```bash
curl -s https://api.siliconflow.cn/v1/images/generations \
  -H "Authorization: Bearer $IMAGE_API_KEY" -H "Content-Type: application/json" \
  -d '{"model":"Kwai-Kolors/Kolors","prompt":"…","image_size":"1024x1024"}' \
  | python -c "import sys,json,base64,pathlib;d=json.load(sys.stdin);pathlib.Path('img/a.png').write_bytes(base64.b64decode(d['images'][0]['url'].split(',')[-1]))"
```

That produces `img/a.png`; put `"src": "img/a.png"` in the spec. **That is the first moment
the plugin sees the image at all.**

**Paths resolve relative to the spec file, not to the working directory.** The usual shape
is an `img/` folder beside the spec:

```json
{"kind": "image", "name": "facade", "src": "img/facade.png", "x": 0, "y": 0, "w": 1280, "h": 720, "bleed": true}
```

Absolute paths work but stop being portable the moment the spec moves. And a wrong path is
not silent — the engine tells you the exact absolute path it looked at:

```
slides[0].layers[0].src: file not found: …/img/not-there.png
```

## The engine underneath

The tool is a thin surface over `engine/pptc/` (~27,600 lines). What it does that
a presentation library does not:

- **Type is measured, not guessed.** Chinese line-breaking, per-family metrics,
  a readability floor per register (`prose` 16px, `note` 14px), and a 40-glyph
  prose line cap, so a box knows its height before it is drawn.
- **The audit reads rendered pixels.** Contrast and blank-page checks run on the
  PNGs, not on the spec, because a spec can be arithmetically perfect and still
  render as a grey rectangle.
- **Native objects only.** Text stays text (`a:rPr`, selectable, editable), shapes
  stay shapes, and a picture used as a fill stays a picture.

**One thing this README used to advertise, and no longer does.** There is a second
authoring surface in the engine — a `figure` block inside a `composition`, which
derives a chart's geometry from a content graph instead of you placing it. It works:
`figure-label-misbound` refuses a label that is not a fragment of the source text,
`figure-measure-mismatch` refuses an axis that names a quantity the rule never
computed, and a node's `kind`/`weight` are validated on load.

It is not described here as a route you should take, for one measured reason: **the
`ppt-deck` skill does not mention it once** (0 occurrences of `figure`, `proposal` or
`composition` in 631 lines). That is deliberate — a `composition` takes the whole
page and lays it out from one of fifteen named `strategy` values plus `bands` ratios,
which is a template with extra steps, and this plugin exists to not be that. If you
want it anyway, read `engine/pptc/compose.py` and `figrender.py`; nothing stops you.
The skill will keep teaching the hand-placed route, which is the one the product
backs.

## Limitations

* Preservation and coverage checks are **lexical**: they measure whether a node's
  bigrams and numbers reappear near each other. They cannot see a passage that
  keeps the wording and reverses the meaning. Pages still need human eyes.
* **Image generation is not part of the plugin.** There is no image tool here. Any
  text-to-image tool in the host is equally valid — generate the file, put its
  path in the spec's `image` layer, and the build resolves it relative to the
  spec directory. What the deck requires is that the asset exists and suits the
  page; how it was made is not this plugin's business. What the plugin *does* own is the
  instruction: the skill and the sidebar panel both tell the model to find the host's image
  tool and use it, because a manual that treats pictures as optional produces decks with none.
* Font substitution is detected and reported, not prevented: name a family the
  machine does not have and `font-not-installed` blocks the deck, because the renderer
  would fall back and every box the author measured at that family's metrics would be
  wrong. Install the family, or name one this machine has.
* The five impact numbers (`lead`, `typeSteps`, `bleed`, `ink`, `air`) are **reported, not
  enforced**. `compose` returns them per page and for the deck, measured on the rendered
  pixels, so the skill's targets can be checked instead of guessed — but they are not yet
  parameters you can set and have the build aim at.
* **Nine criteria the audit used to carry have been deleted, and three more are
  unreachable.** The three still in the codebase — `timid-concept` and
  `template-output` (`merit.py`), `image-not-integrated` (`compose.py`) — live in
  modules the single tool does not call, so they cannot fire. The other nine
  (`default-composition`, `palette-drift`, `type-system-drift`, `body-scale-drift`,
  `continuity-broken`, `accent-missing`, `few-strong-pages`, `geometry-orphan`,
  `image-treatment-drift`) are **gone from `engine/`**: they were retired, not merely
  unreachable, and `scripts/_r21_codes.py` lists them under `retired` with their
  ablations. The concrete template checks (`template-side-by-side`, `template-card-row`,
  `template-stack`) are on the audit path and do fire.

<!-- KNOWN-LIMITS:BEGIN -->

## 已知限制

**这一节是手写的，不是生成的。** 它以前写着「生成自 `engine/pptc/defers.py`」，而那个文件不存在，
也没有任何脚本在生成这一节；下面还写着由 `_r18_selfcheck` 核对，而那个脚本已经退役（19/30，
不进任何门禁），**并且已于 2026-12-03 删除**——一个永远绿不了的自检留在仓库里只会教人忽略检查。一句老实话比一个假的自动生成声明有用——这也是这个项目一直在修的同一种病。

| 限制 | 是什么 | 能做的是 |
| --- | --- | --- |
| **图片不在插件里** | 没有生图工具。任何能产出图像文件的工具都行；spec 只写路径，相对 spec 目录解析 | 生成图，写进 `image` 层。**但找图这件事由模型主动做**：skill 与面板都要求先判断哪几页该有图，再自己去查这台 DSH 装了哪个生图工具 |
| **五个冲击读数只报不强制** | `lead` / `typeSteps` / `bleed` / `ink` / `air` 是读数，不是构建参数 | 对着读数改，别指望引擎去追一个目标 |
| **`ops` 路径已关闭** | 2026-12-02 删掉 `opres` / `geo`；`slides[].ops` 的旧稿会得到一句明话，不是 `ModuleNotFoundError`。理由：求解器的输入里没有"这一页唯一的那一个动作"，所以它产出的坐标必然等宽等距 | 只写 `layers`，坐标自己定 |
| **`deck.content` 路的图形模块在默认稿上一行都不跑** | `figrender` / `figures` / `visual` / `encoding` / `operators` / `apparatus` / `textlayout` / `merit` / `identity` / `metaphor_layout` / `benchmark` 只被 `deck.content` 或 figure 块拉进来；手写 `layers` 的稿不走那条路（见 `STATUS.md` §1.1） | 改它们不会改变手写稿的产出——别以为自己改好了 |
| **九条判据已删除，三条不可达** | `default-composition` 等 9 条已从 `engine/` 移除（`_r21_codes.py` 的 `retired` 组有消融）；`timid-concept` / `template-output` / `image-not-integrated` 在单工具不调的模块里 | 不要指望它们报警 |
| **`near-misalignment` 有 2–9px 的光学缩进** | 组合版面固有的视觉效果，报 info，不阻断 | 接受 |
| **计数类判据已退役** | 文本框数 / 字号数 / 密度连续段 / `too-many-type-sizes` / `uniform-density` —— 它们把「少放一点更安全」变成目标 | 见 `_r21_codes.py` 的 `retired` 组 |
| **图片会被放大** | 本机生成的图往往小于版心，`image-upscaled` 每张报一条 minor | 生成更大的图，或接受它 |
| **一页一个论点** | 复杂论证拆页，而不是缩字号 | 拆页 |

<!-- KNOWN-LIMITS:END -->


