// The left-sidebar panel: one row in the sidebar, one full page behind it.
//
// **This file was rewritten because the first version was a form, not a tool.**
//
// What was wrong with it, concretely, from looking at `_panel-preview/panel-light.png`:
//
//   1. **The first thing under the title was a paragraph of developer prose** — "调用
//      dsh-ppt-creative 这个说法是不会生效的：dsh-ppt-creative 是包名，模型那边只有工具…".
//      That sentence answers a question only the plugin's author has. A person opening this
//      panel wants to make a deck.
//   2. **Three disclaimer paragraphs at the bottom were taller than the form itself.** They
//      were true, and none of them belonged here: "照片铺满横版会被裁" is the skill's business,
//      and "pass 只担保几何" is a footnote about the audit. A panel is not a README.
//   3. **No grouping.** Brief / page count / image folder were one undifferentiated stack,
//      so the eye had nowhere to land.
//   4. **A 120px box for page count** — a field that holds one or two characters.
//   5. **Two grey buttons with no hierarchy beyond fill colour**, and no indication of what
//      happens next after either one is pressed.
//
// The structure now, top to bottom: **what you are about to do** (one line, no jargon) →
// **the commission** (the one thing that matters, given the most space) → **two settings**
// (page count, photos — compact, side by side) → **one primary action** → **what it will
// send you** (a live preview of the prompt, collapsed) → **three answers to questions a
// person actually asks** (how do photos get in / why is my deck cropped / can I trust `pass`),
// in a disclosure, not in the flow.
//
// Registration shape copied from `dsh-client-ui-schedule` (src/client/index.ts):
//   `main`             — keyed by PANEL_ID, the page
//   `sidebar.panellist`— `id` equal to that key, the row that selects it
// Selecting a panel id with no `main` entry throws, so the two ids are one constant.
//
// Token names were verified against the host's `design-platform.css`, not guessed: the first
// draft asked for `--dsw-alias-text-primary`, `--dsw-alias-input-bg` and three more that **do
// not exist**, and each fell through to its fallback — nearly right in light mode, invisible
// in dark. `_panel-preview/` renders this file with the real tokens in both themes and reports
// every `var()` the theme cannot resolve, plus the lowest contrast ratio per theme.
//
// Body copy uses `--dsw-alias-label-secondary` (5.80:1 light, 9.25:1 dark) rather than the
// host's caption grey `--dsw-alias-label-tertiary` (3.71:1 on white) — measured, not guessed.

window.__ModuleLoader__.load({
  id: 'dsh-ppt-creative',
  factory(require) {
    const React = require('react')
    const h = React.createElement

    const PANEL_ID = 'ppt-creative'

    const PAGE_PRESETS = ['6', '8', '10', '12']
    // ---- one small icon: a ruled page, drawn from two shapes -------------------------
    function PanelIcon() {
      return h('svg', {
        viewBox: '0 0 16 16',
        width: 16,
        height: 16,
        'aria-hidden': true,
        style: { display: 'block' },
        fill: 'none',
        stroke: 'currentColor',
        strokeWidth: 1.4,
        strokeLinecap: 'round',
      },
        h('rect', { x: 3.2, y: 1.8, width: 9.6, height: 12.4, rx: 1.2 }),
        h('path', { d: 'M5.6 5.2h4.8M5.6 8h4.8M5.6 10.8h2.8' }),
      )
    }

    // ---- the page -------------------------------------------------------------------
    function Panel(props) {
      const workspace = props.workspace || null
      const [brief, setBrief] = React.useState('')
      const [pages, setPages] = React.useState('8')
      const [where, setWhere] = React.useState('')
      const [status, setStatus] = React.useState(null)
      const [showPrompt, setShowPrompt] = React.useState(false)
      const [showNotes, setShowNotes] = React.useState(false)
      const [picking, setPicking] = React.useState(false)

      const hasBrief = String(brief || '').trim().length > 0

      // **目录选择走宿主的原生选择器，不自己造一个假的。**
      //
      // `ctx.uiWorkspace.pickDirectory()` 是宿主自己的接口（见
      // `dsh-client-ui-directory-picker-native`）：桌面端走 bridge，其余走 Host 的
      // OS 对话框，返回 `Promise<string | null>`，取消是 `null`。
      //
      // 它**需要授权**（宿主那边 `remoteAccess.whenAccess('directoryPicker/pick')`），
      // 所以在没有这个权限的宿主上会 reject。三条路都要有出口：成功填路径、取消不吭声、
      // 拒绝就把输入框交给人手填——**不能让按钮点了没反应**。
      const browse = () => {
        const pick = workspace && typeof workspace.pickDirectory === 'function'
          ? workspace.pickDirectory
          : null
        if (!pick) {
          setStatus({ tone: 'warn', text: '这个宿主没有目录选择器，路径手动填一下。' })
          return
        }
        setPicking(true)
        Promise.resolve(pick.call(workspace)).then(
          (picked) => {
            setPicking(false)
            if (typeof picked === 'string' && picked) {
              setWhere(picked)
              setStatus(null)
            }
            // null = 用户取消，不吭声是对的
          },
          (reason) => {
            setPicking(false)
            setStatus({
              tone: 'warn',
              text: '打不开目录选择器（'
                + (reason && reason.message ? reason.message : String(reason))
                + '），路径手动填一下。',
            })
          },
        )
      }

      const prompt = React.useMemo(() => {
        const count = String(pages || '').trim() || '8'
        const photos = String(where || '').trim()
        const lines = [`用 ppt-deck 这个 skill 做一套 ${count} 页的册子。`, '']
        if (photos) {
          lines.push(`图片目录在 ${photos}，里面能用的图都用上。`, '')
        }
        lines.push(
          '纪律：',
          '1. 委托里的数一个不改、一个不增；开工第一步先把这些数核一遍，',
          '   有不成立的关系就写进口径，别在页上摆等号。',
          '2. 写 spec 之前，每页先答那六个问题；册级的问题排在页级前面。',
          '3. 出图之后一次只改一件事。',
        )
        // **配图这一条会进 prompt，而且放在纪律里，不是备忘。**
        //
        // 实测：作者两轮都没生图，我问他为什么，他说"插件不是不联网吗"。
        // 那是手册旧措辞教出来的（"三条来源、内建通道零条"读成了"不用图"）。
        // 现在手册改了，面板也把这一句带进委托——**模型不用先去读手册才知道该配图。**
        if (photos) {
          lines.push('4. 配图：目录里的图先用；还需要图的页，自己查这套 DSH 装了哪个生图工具，')
          lines.push('   有就主动生成，别等我说。查法见 skill 的「图片到底怎么进来」。')
        } else {
          lines.push('4. 配图：开工前先判断哪几页该有图；要图就自己查这套 DSH 装了哪个生图工具，')
          lines.push('   有就主动生成，别等我说。查法见 skill 的「图片到底怎么进来」。')
        }
        lines.push(
          '',
          '材料：',
          String(brief || '').trim(),
        )
        return lines.join('\n')
      }, [brief, pages, where])

      const start = () => {
        if (!hasBrief) {
          setStatus({ tone: 'warn', text: '先写点材料——没有委托，它只会做出一套正确的空册子。' })
          return
        }
        const send = workspace && typeof workspace.startSession === 'function'
          ? workspace.startSession
          : null
        if (send) {
          send.call(workspace, undefined, { prompt, whenDraftExists: 'append' })
          setStatus({ tone: 'ok', text: '已开一个新会话，委托发过去了。' })
          return
        }
        copy('这个宿主没有会话接口，已经把这段话复制到剪贴板。')
      }

      const copy = (done) => {
        const clip = typeof navigator !== 'undefined' ? navigator.clipboard : null
        if (clip && typeof clip.writeText === 'function') {
          clip.writeText(prompt).then(
            () => setStatus({ tone: 'ok', text: done || '已复制。' }),
            () => setStatus({ tone: 'warn', text: '复制没成功，展开下面那段话手动选。' }),
          )
          setShowPrompt(true)
          return
        }
        setShowPrompt(true)
        setStatus({ tone: 'warn', text: '这个环境没有剪贴板，展开下面那段话手动选。' })
      }

      // ---- atoms --------------------------------------------------------------------
      const label = (text) => h('div', {
        style: {
          fontSize: 12,
          fontWeight: 500,
          letterSpacing: '.01em',
          color: 'var(--dsw-alias-label-secondary)',
          margin: '0 0 7px',
        },
      }, text)

      const inputStyle = {
        width: '100%',
        boxSizing: 'border-box',
        padding: '9px 11px',
        fontSize: 13,
        lineHeight: 1.55,
        color: 'var(--dsw-alias-label-primary)',
        background: 'var(--dsw-specific-input-major)',
        border: '1px solid var(--dsw-alias-border-l2)',
        borderRadius: 'var(--dsw-radius-md, 8px)',
        fontFamily: 'inherit',
        outline: 'none',
      }

      const chip = (value, active) => h('button', {
        type: 'button',
        key: value,
        onClick: () => setPages(value),
        'aria-pressed': active,
        style: {
          flex: 1,
          padding: '8px 0',
          fontSize: 13,
          fontVariantNumeric: 'tabular-nums',
          cursor: 'pointer',
          color: active
            ? 'var(--dsw-alias-label-primary-foreground)'
            : 'var(--dsw-alias-label-secondary)',
          background: active
            ? 'var(--dsw-alias-button-primary-fill)'
            : 'var(--dsw-specific-input-major)',
          border: active
            ? '1px solid var(--dsw-alias-button-primary-fill)'
            : '1px solid var(--dsw-alias-border-l2)',
          borderRadius: 'var(--dsw-radius-md, 8px)',
          transition: 'background 120ms, color 120ms',
        },
      }, value)

      // **主按钮不在"看起来禁用"和"其实能点"之间骑墙。**
      //
      // 第一版给没写委托的按钮加了 `opacity: .55`，但 onClick 照样能触发、弹一句提示。
      // 那是最差的一种：灰得像禁用，点了又有反应，两边都不成立。
      // 现在用真的 `disabled`——委托为空时它是真的按不动，
      // 而"为什么按不动"由下面那行提示回答，不靠按钮自己暗示。
      const primaryStyle = {
        padding: '9px 18px',
        fontSize: 13,
        fontWeight: 500,
        cursor: hasBrief ? 'pointer' : 'not-allowed',
        color: 'var(--dsw-alias-label-primary-foreground)',
        background: 'var(--dsw-alias-button-primary-fill)',
        border: 'none',
        borderRadius: 'var(--dsw-radius-md, 8px)',
        opacity: hasBrief ? 1 : 0.45,
      }

      const statusLine = status
        ? h('div', {
            role: 'status',
            style: {
              marginTop: 12,
              padding: '9px 11px',
              fontSize: 12.5,
              lineHeight: 1.55,
              borderRadius: 'var(--dsw-radius-md, 8px)',
              color: 'var(--dsw-alias-label-primary)',
              background: 'var(--dsw-alias-interactive-bg-hover)',
              borderLeft: '3px solid ' + (status.tone === 'warn'
                ? 'var(--dsw-alias-label-secondary)'
                : 'var(--dsw-alias-button-primary-fill)'),
            },
          }, status.text)
        : null

      const section = (title, hint, body) => h('section', { style: { marginBottom: 22 } },
        h('div', {
          style: {
            display: 'flex',
            alignItems: 'baseline',
            gap: 8,
            margin: '0 0 9px',
          },
        },
          h('span', {
            style: {
              fontSize: 13,
              fontWeight: 600,
              color: 'var(--dsw-alias-label-primary)',
            },
          }, title),
          hint ? h('span', {
            style: { fontSize: 11.5, color: 'var(--dsw-alias-label-secondary)' },
          }, hint) : null,
        ),
        body,
      )

      // ---- the page -----------------------------------------------------------------
      return h('div', {
        style: {
          padding: '22px 22px 44px',
          maxWidth: 640,
          color: 'var(--dsw-alias-label-primary)',
          overflowY: 'auto',
          height: '100%',
          boxSizing: 'border-box',
          fontSize: 13,
          lineHeight: 1.6,
        },
      },

        // -- header: one line, no jargon. -------------------------------------------
        h('div', { style: { marginBottom: 22 } },
          h('h1', {
            style: {
              margin: 0,
              fontSize: 17,
              fontWeight: 600,
              letterSpacing: '-.01em',
              color: 'var(--dsw-alias-label-primary)',
            },
          }, '欢迎使用 dsh-ppt-creative'),
          h('p', {
            style: {
              margin: '5px 0 0',
              fontSize: 12.5,
              color: 'var(--dsw-alias-label-secondary)',
            },
          }, '写清材料，它会带着这套册子的规矩把活派下去。'),
        ),

        // -- the commission: the only field that matters ----------------------------
        section('委托', '场合 · 听众 · 讲还是发 · 材料里的数照抄',
          h('textarea', {
            value: brief,
            rows: 9,
            placeholder: '例：市住建局立项评审会，讲给 7 位评委；会后单独发给 3 位没到会的负责人。\n\n材料：全市 42 万套、一个批 200 件、一年在建 5000 个批、现在每批抽 24 件……',
            onChange: (event) => { setBrief(event.target.value); setStatus(null) },
            style: {
              ...inputStyle,
              padding: '11px 12px',
              lineHeight: 1.68,
              resize: 'vertical',
              minHeight: 168,
            },
          }),
        ),

        // -- two settings, compact -------------------------------------------------
        section('设置', null,
          h('div', { style: { display: 'flex', gap: 18, alignItems: 'flex-start' } },
            h('div', { style: { width: 214, flex: 'none' } },
              label('页数'),
              // **预设只是快捷方式，不是白名单。**
              //
              // 我上一版把自由输入删了，只留 6/8/10/12 四个 chip —— 那等于告诉作者
              // "册子只能是偶数页"。7 页、9 页、13 页都是正常长度，一个只能点不能填的
              // 字段不是简化，是限制。
              //
              // 现在：chip 点一下把数字填进输入框，输入框自己永远可以改。
              h('input', {
                value: pages,
                inputMode: 'numeric',
                onChange: (event) => {
                  const next = event.target.value.replace(/[^\d]/g, '').slice(0, 3)
                  setPages(next)
                },
                placeholder: '8',
                style: { ...inputStyle, padding: '7px 10px', fontSize: 13 },
              }),
              h('div', { style: { display: 'flex', gap: 6, marginTop: 6 } },
                PAGE_PRESETS.map((value) => chip(value, String(pages) === String(value))),
              ),
            ),
            h('div', { style: { flex: 1, minWidth: 0 } },
              label('图片目录'),
              h('div', { style: { display: 'flex', gap: 6 } },
                h('input', {
                  value: where,
                  onChange: (event) => setWhere(event.target.value),
                  placeholder: '留空就是不放图',
                  style: { ...inputStyle, flex: 1, minWidth: 0 },
                }),
                h('button', {
                  type: 'button',
                  onClick: browse,
                  disabled: picking ? true : undefined,
                  title: '选一个本地目录',
                  style: {
                    flex: 'none',
                    padding: '0 13px',
                    fontSize: 12.5,
                    cursor: picking ? 'progress' : 'pointer',
                    color: 'var(--dsw-alias-label-secondary)',
                    background: 'transparent',
                    border: '1px solid var(--dsw-alias-border-l2)',
                    borderRadius: 'var(--dsw-radius-md, 8px)',
                    whiteSpace: 'nowrap',
                  },
                }, picking ? '…' : '浏览'),
              ),
              h('p', {
                style: {
                  margin: '6px 0 0',
                  fontSize: 11.5,
                  lineHeight: 1.5,
                  color: 'var(--dsw-alias-label-secondary)',
                },
              }, '可以用 DSH 已装的生图工具自动出图，也可以直接放本地目录里的图片。'),
            ),
          ),
        ),

        // -- one primary action ----------------------------------------------------
        h('div', { style: { display: 'flex', gap: 9, alignItems: 'center', flexWrap: 'wrap' } },
          h('button', {
            type: 'button',
            onClick: start,
            disabled: !hasBrief,
            style: primaryStyle,
          }, '开始'),
          h('button', {
            type: 'button',
            onClick: () => copy(),
            style: {
              padding: '9px 14px',
              fontSize: 13,
              cursor: 'pointer',
              color: 'var(--dsw-alias-label-secondary)',
              background: 'transparent',
              border: '1px solid var(--dsw-alias-border-l2)',
              borderRadius: 'var(--dsw-radius-md, 8px)',
            },
          }, '复制这段话'),
          h('button', {
            type: 'button',
            onClick: () => setShowPrompt((value) => !value),
            style: {
              padding: '9px 4px',
              fontSize: 12.5,
              cursor: 'pointer',
              color: 'var(--dsw-alias-label-secondary)',
              background: 'transparent',
              border: 'none',
              textDecoration: 'underline',
              textUnderlineOffset: 3,
            },
          }, showPrompt ? '收起' : '看它要发什么'),
        ),

        statusLine,

        // -- why the button is not pressable, said out loud -------------------------
        !hasBrief && !status
          ? h('p', {
              style: {
                margin: '10px 0 0',
                fontSize: 12,
                lineHeight: 1.55,
                color: 'var(--dsw-alias-label-secondary)',
              },
            }, '上面那段「委托」是必填的——没有它，只会得到一套正确的空册子。')
          : null,

        // -- the prompt, only when asked for ---------------------------------------
        showPrompt ? h('pre', {
          style: {
            margin: '14px 0 0',
            padding: '12px 13px',
            fontSize: 11.5,
            lineHeight: 1.6,
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
            color: 'var(--dsw-alias-label-primary)',
            background: 'var(--dsw-specific-input-major)',
            border: '1px solid var(--dsw-alias-border-l2)',
            borderRadius: 'var(--dsw-radius-md, 8px)',
            fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
            maxHeight: 220,
            overflow: 'auto',
          },
        }, prompt) : null,

        // -- the three real questions, in a disclosure ------------------------------
        h('div', { style: { marginTop: 26, paddingTop: 18, borderTop: '1px solid var(--dsw-alias-border-l2)' } },
          h('button', {
            type: 'button',
            onClick: () => setShowNotes((value) => !value),
            style: {
              padding: 0,
              fontSize: 12.5,
              cursor: 'pointer',
              color: 'var(--dsw-alias-label-secondary)',
              background: 'transparent',
              border: 'none',
              textAlign: 'left',
            },
          }, (showNotes ? '▾ ' : '▸ ') + '三件常问的'),
          showNotes ? h('div', { style: { marginTop: 12 } },
            [
              ['图从哪来', '插件可以调用 DSH 已有的生图工具，也可以用图片目录里的图片。目录留空就不放图。'],
              ['为什么满幅照片会被裁', '1:1 的方图放进 16:9 会丢掉约 44%，竖图更多。要满幅就得接受裁切，不接受就别做满幅。'],
              ['pass 能担保什么', '只担保几何和像素看得见的硬错。内容对不对它看不见——页上印着一个不成立的等号，它照样给 pass。'],
            ].map(([q, a]) => h('div', { key: q, style: { marginBottom: 12 } },
              h('div', {
                style: {
                  fontSize: 12,
                  fontWeight: 500,
                  color: 'var(--dsw-alias-label-primary)',
                  marginBottom: 3,
                },
              }, q),
              h('p', {
                style: {
                  margin: 0,
                  fontSize: 12,
                  lineHeight: 1.62,
                  color: 'var(--dsw-alias-label-secondary)',
                },
              }, a),
            )),
          ) : null,
        ),
      )
    }

    return {
      // `uiWorkspace` is optional on purpose: a host without it still gets the copy path, so
      // the panel degrades instead of throwing (a throwing slot entry blanks the slot).
      inject: ['slots'],
      apply(ctx) {
        const workspace = (() => {
          try {
            return ctx.get ? ctx.get('uiWorkspace') : undefined
          } catch (error) {
            return undefined
          }
        })()

        ctx.effect(() => ctx.slots.inject('main', () => ctx.slots.register({
          name: 'main',
          key: PANEL_ID,
          inject: () => ({ workspace }),
        }, Panel)))

        ctx.effect(() => ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
          name: 'sidebar.panellist',
          id: PANEL_ID,
          order: 40,
          label: 'ppt-creative',
        }, PanelIcon)))
      },
    }
  },
})
