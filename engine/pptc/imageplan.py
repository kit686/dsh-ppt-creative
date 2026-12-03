"""Image Integration: plan the picture before asking for it, then place it fused.

A generated image dropped into a box is stock photography with extra steps. What
makes an image part of a page is decided *before* it exists:

* what job it does (subject, evidence, atmosphere, metaphor, data carrier);
* where its subject sits, so the headline's column is left empty;
* which way the light comes, so it agrees with the page's other light;
* what it will be cropped to, so nothing important lands outside the frame;
* whether it will be masked, veiled, type-filled, or used as a plate.

``plan()`` produces that record, ``prompt()`` turns it into a text-to-image prompt
with the deck's shared style prefix, and ``verify()`` checks the result once the
file exists — aspect, tone, whether the reserved negative space is actually
negative. The prompt prefix is what keeps ten images looking like they came from
one shoot instead of one search engine.
"""

from __future__ import annotations

import os

from PIL import Image, ImageStat

# Where the subject goes, and therefore where the type may go. Named as a grid
# because that is how the instruction to the image model has to read.
#
# Each zone carries a Chinese note for the *human* reading the plan and an English
# note for the *model* reading the prompt. Mixing the two inside one prompt is what
# makes a text-to-image model produce a collage of half-understood clauses, so the
# prompt is assembled entirely in English while the plan record stays Chinese.


CROP_MODES = {
    'bleed':   (16 / 9, '满版出血，整页为图'),
    'band':    (3.1,   '全宽横带，高度约页面的三分之一'),
    'plate':   (1.35,  '偏方的图版，适合与文字并置'),
    'figure':  (1.5,   '四比三图版，带图注'),
    'slice':   (0.42,  '极窄竖条，被网格切开使用'),
    'square':  (1.0,   '正方形，适合蒙版成圆'),
    'portrait': (0.72, '竖向图版，约占半页'),
}


def scrim_for(dna, plan_record: dict, *, strength: float = 0.86,
              edge: str | None = None) -> dict:
    """The gradient veil that makes text legible over a photograph.

    This is the mechanism behind "text embedded in the visual space": rather than
    putting type in a separate band, the photograph is dimmed *where the type will
    be*, along the same edge the plan reserved. The veil is a real gradient fill, so
    it stays editable and it adapts if the picture is swapped.

    ``edge`` names the side the type occupies (``left``/``right``/``top``/``bottom``)
    and is what the gradient darkens. The angle is derived from it — 0° darkens the
    left, 180° the right — so callers pass a *side*, never an angle. Passing the
    subject's side by mistake dims the photograph exactly where nobody is looking and
    leaves the words on the bright half.
    """
    palette = dna.palette
    ink = palette.get('ink', '#000000')
    side = edge or plan_record.get('scrim') or 'left'
    angle = {'left': 0, 'right': 180, 'top': 90, 'bottom': 270}.get(side, 0)
    peak = int(round(strength * 100))
    # A long, soft ramp: a short one produces a visible seam across the photograph,
    # which reads as a rendering bug rather than as light falling off.
    return {
        'angle': angle,
        'gradient': [
            {'pos': 0, 'color': ink, 'opacity': peak},
            {'pos': 38, 'color': ink, 'opacity': int(peak * 0.82)},
            {'pos': 62, 'color': ink, 'opacity': int(peak * 0.52)},
            {'pos': 82, 'color': ink, 'opacity': int(peak * 0.18)},
            {'pos': 100, 'color': ink, 'opacity': 0},
        ],
    }


