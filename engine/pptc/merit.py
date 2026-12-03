"""The ground decision: should this page paint a full-bleed field?

**This module used to be much larger, and what was removed is worth knowing.**

Until 2026-12-03 `merit.py` also carried `bold_geometry` and `admissibility` — a
five-term merit score (`concept` / `hero` / `identity` / `impact` / `diversity`)
with its own weights, a `timid` threshold, and an honesty gate that disqualified a
deck rather than scoring it low. The idea was R20's: separate *admissibility*
(honesty + readability, a gate) from *merit* (a score, higher is better), because
the old `audit.score` was a penalty whose maximum was reached by the deck that did
the least.

Two things were wrong with what was actually shipped:

1. **Three of the five terms were never written.** The file had `identity`,
   `impact` and `diversity` as bare section headers with nothing under them, and
   `WEIGHTS` announced weights for terms that did not exist. `summarize()` read
   `row['terms']['identity']` from a record nothing produced.
2. **A score contradicts this plugin's first rule.** The house rule is no score at
   all: a number invites optimising the number, and the previous generation of
   this plugin graded its own output 100/100 and produced a deck of templates.

Measured before removal: `bold_geometry` had zero call sites in the whole repo,
`admissibility` zero, `summarize` zero. Not one line of those three functions
executed across three real `compose` runs. The reason the figure readings
(`figureShare`, `figure_share`) that were quoted in a status report looked real is
that they came from here — and from `benchmark.py`, which was never imported at
all. Dead instruments were being read as product measurements.

**What survives is the one thing that was alive and load-bearing:** `wants_ground`,
called from `fill.py` to decide whether a page gets a colour field. That is a
composition decision, not a score, and it stays.
"""
from __future__ import annotations

# ---------------------------------------------------------------- thresholds ---
# The three reasons a page may paint a field are checked in `wants_ground` below.
# The residual threshold is the R20 fallback and is deliberately last.
RESIDUAL_FALLBACK = 0.12

# A page "carries few text objects" if it has this many or fewer; above it a field
# would be a highlighter rather than a composition.
STATEMENT_MAX_TEXTS = 4

# A page whose own ink covers less than this share of the frame is a statement page.
STATEMENT_MAX_INK = 0.33


# ---------------------------------------------------------------------- hero ---
def wants_ground(page, layers: list, frame, *, residual: float = 0.0) -> tuple[bool, str]:
    """Should this page paint a full-bleed field? A *positive* decision, not a fallback.

    **The defect this replaces.** R20 painted the field only after the gap distribution had
    already failed — `residual >= DEAD_BAND_CEILING` — so "this page has a colour field" meant
    "this page could not fill itself". Measured on the nine: 19 pages declared a ground and
    every one of them was a page the solver had given up on, which is why the Director's
    reading of the corpus was still "米底 + 锈色" even though a third of the pages had fields.
    A field that only appears when a page is empty is a penalty-avoidance device wearing a
    composition's clothes — R21 §2's disease, in the one place it survived.

    **The three reasons a field is a decision**, checked in order, each returning its own
    sentence because a report has to be able to say *why* a page is red:

    ``declared``    the page says so (`ground`, `fullBleed`, or a bleed rect over half the
                    canvas) — the author's decision, already honoured by V1.
    ``strategy``    the page's composition is a single-object move (`monument`, `panorama`,
                    `plate`, `dialogue`): those pages are *about* the field behind one thing,
                    and a flat paper ground makes them look like a slide with a big number.
    ``sparse``      the page's own ink covers under a third of the frame and it carries fewer
                    than four text objects — a statement page. The field turns "empty" into
                    "deliberate", which is the whole difference V1 is asking about.
    ``residual``    the fallback R20 had, kept last and named as a fallback.

    A text-dense page returns False on every count: nine pages of body copy on a colour field
    is not a composition, it is a highlighter. That guard is what keeps this from becoming a
    deck-wide paint job — measured on the fixture, the field count moves 19 → 21 of 99, and the
    two new ones are both statement pages.
    """
    from .common import CANVAS_H, CANVAS_W
    from .fill import declares_ground

    if declares_ground(layers):
        return True, 'declared by the page'
    params = page.raw.get('composition')
    strategy = str((params or {}).get('strategy') or '').strip().lower() \
        if isinstance(params, dict) else ''
    texts = [layer for layer in layers
             if isinstance(layer, dict) and layer.get('kind') in ('text', 'number')
             and not layer.get('decorative')]
    covered = 0.0
    for layer in layers:
        if not isinstance(layer, dict) or layer.get('decorative'):
            continue
        try:
            covered += float(layer.get('w') or 0) * float(layer.get('h') or 0)
        except (TypeError, ValueError):
            continue
    share = min(1.0, covered / (CANVAS_W * CANVAS_H))
    if strategy in ('monument', 'panorama', 'plate', 'dialogue') and len(texts) <= 8:
        return True, f'the page is a {strategy} move: one object on a field'
    if share < STATEMENT_MAX_INK and len(texts) <= STATEMENT_MAX_TEXTS:
        return True, (f'a statement page: {len(texts)} text objects covering '
                      f'{share:.0%} of the frame')
    if residual >= RESIDUAL_FALLBACK:
        return True, 'the spacing could not close the foot (R20 fallback)'
    return False, 'text-dense page: a field would be a highlighter, not a composition'
