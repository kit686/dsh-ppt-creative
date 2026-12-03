"""A real layout for a structural figure that has more than six nodes.

**The gap this module closes.** `compose._metaphor_graph` drew its nodes on a lattice of
`ceil(n/3)` rows and three columns, with the pitch scaled down until the lattice fitted the
box. Up to six nodes that is a perfectly good arrangement: two rows of three reads as a
comparison. At seven it is not a layout at all — the third row is created only to hold the
seventh node, the discs shrink by about a third to keep the lattice inside its column, and
the label row under each disc starts touching its neighbour's. The engine did not refuse the
seventh node and did not report it either: **no audit code governs this**, because the
overflow expresses itself as a smaller disc and a tighter gap, both of which are legal
geometry. It was filed in `defers.ROWS` as the project's one *deferred* item and scheduled
for this round.

**What replaces the lattice.** A layered solve:

1. **Layers from the edges.** `layer[b] = max(layer[a] + 1)` over every declared link, in a
   bounded number of passes, so a cycle cannot hang it. A graph with no links puts every node
   in layer 0, which is exactly the old lattice's one row — the degenerate case degrades to
   the thing it replaced.
2. **Columns from layers.** One column per layer, in link order. A node with no links is
   attached to the shortest column, because an unconnected node belongs where it does not
   elongate the figure.
3. **Relaxation.** A fixed number of passes of two forces: every pair closer than the
   clearance is pushed apart, every link longer than its preferred length is pulled together.
   Iteration order is the node index, the numbers are rounded each pass, and **there is no
   random source**: the same input produces the same string to the last decimal. That is a
   stronger guarantee than a seeded RNG, and it is what "可复算" is tested on (solve the same
   input twice, compare).
4. **One fit, then labels.** The diameter is settled *once*, from the smallest solved gap, so
   the discs cannot overlap however the solve moved them; then labels are placed greedily
   around each disc, trying eight anchors and scoring each by the collisions and edge
   crossings it would cause.

**Why the label placement is greedy and not a second solver.** A label is a box with a
measured width, and the question "where does it not collide" is decidable by trying. Eight
candidates per node, in a fixed order, scored by a stated penalty, is a layout whose result a
reader can check by eye against the rule — which is the only kind of layout this project has
ever accepted. The alternative (a second force simulation for the labels) would be a second
answer to the same question, and this project has one rule about that.

**What it does not do.** It does not choose which nodes exist, it does not invent weights, and
it does not make a seven-node figure into a good *idea*. A page with seven equally weighted
nodes drawn beautifully is still a page that should have been a table; the layout is the
prerequisite for that editorial judgement, not a substitute for it.
"""

from __future__ import annotations

import math

# Above this many nodes the lattice stops being a comparison and becomes a table of discs.
# The number is the one `defers.ROWS` named, and the one the Director's T1 repeats.
METAPHOR_GRID_MAX = 6

# The solver's identity, stamped on every node it places, so a report can tell which geometry
# it is looking at without diffing the source.
SOLVER = 'layered'

# A fixed seed. **It is used for one thing** — the rotation of the candidate label anchors —
# and the layout is valid under any seed, which is what makes it a parameter rather than a
# hidden dependence. A self-check solves two seeds and demands that both are collision-free.
METAPHOR_SEED = 20261129

# Relaxation. The pass count is fixed, not "until it settles": a loop with a convergence test
# produces a different number of passes on a different machine, and then two runs of the same
# input are two layouts.
RELAX_PASSES = 40

# How far a label sits from its disc's edge, in points.
LABEL_PAD = 6.0

# The eight places a label may go, in preference order. `below` is first because a disc's
# label under it is what every other figure in this engine does, and a page where most labels
# are elsewhere has to earn that.
ANCHORS = (('below', 0.0, 1.0), ('above', 0.0, -1.0),
           ('right', 1.0, 0.0), ('left', -1.0, 0.0),
           ('below-right', 0.707, 0.707), ('below-left', -0.707, 0.707),
           ('above-right', 0.707, -0.707), ('above-left', -0.707, -0.707))

# Penalty weights. A collision is a defect, a crossing is a defect, leaving the box is not —
# it is a refusal — so the three cannot share a magnitude.
PENALTY_COLLISION = 1000.0
PENALTY_CROSSING = 120.0
PENALTY_OUTSIDE = 1e6
PENALTY_PREFERENCE = 0.5


def uses_solver(count: int) -> bool:
    """Does this node count need the layered solve, or is the lattice still a layout?"""
    return int(count) > METAPHOR_GRID_MAX


def solve(count: int, weights, links, box, measure_label, *,
          diameter_cap: float, clearance: float | None = None,
          seed: int = METAPHOR_SEED, passes: int = RELAX_PASSES) -> dict:
    """Positions, diameters and label boxes for one structural figure.

    ``measure_label(index) -> (w, h)`` is the label's measured box: the caller owns type
    measurement (it has the dna), this module owns geometry. ``diameter_cap`` is the largest
    disc the caller would like; the solver is allowed to shrink it and never to grow it.

    Returns ``{'centers', 'diameters', 'labels', 'method', 'seed', 'gap', 'passes',
    'labelCollisions', 'edgeCrossings', 'solved'}``. Every number is rounded at the end, so
    two runs on the same input compare equal as strings.
    """
    x0, y0, w, h = (float(v) for v in box)
    count = int(count)
    weights = [max(1e-6, float(value)) for value in weights]
    top = max(weights) or 1.0
    edges = _edges(links, count)

    if not uses_solver(count):
        return _lattice(count, weights, top, (x0, y0, w, h), measure_label,
                        diameter_cap=diameter_cap, seed=seed)

    layers = _layers(count, edges)
    centers = _seed_positions(count, layers, edges, (x0, y0, w, h))
    min_sep = _initial_clearance(count, layers, w, h, diameter_cap)
    centers = _relax(centers, edges, (x0, y0, w, h), min_sep, passes)
    gap = _min_pair_distance(centers)
    # **The diameter is settled once, from the solved gap.** Scaling the pitch and the discs
    # in two places is how the lattice ended up with discs that overlapped after the fit: the
    # ratio between them has to come from the geometry that exists, not from the request.
    d_max = min(float(diameter_cap), max(12.0, gap * 0.62))
    d_min = max(10.0, d_max * 0.26)
    diameters = [max(d_min, d_max * math.sqrt(weight / top)) for weight in weights]
    labels = _place_labels(count, centers, diameters, edges, (x0, y0, w, h),
                           measure_label, seed=seed)
    return {
        'centers': _round_points(centers),
        'diameters': [round(value, 3) for value in diameters],
        'labels': labels['boxes'],
        'anchors': labels['anchors'],
        'method': SOLVER,
        'seed': int(seed),
        'passes': int(passes),
        'gap': None if gap is None else round(gap, 3),
        'labelCollisions': labels['collisions'],
        'edgeCrossings': labels['crossings'],
        'solved': True,
    }


def _lattice(count, weights, top, box, measure_label, *, diameter_cap, seed) -> dict:
    """The original three-column lattice — kept for ≤6 nodes, and for the record.

    This is the arrangement `_metaphor_graph` has always drawn. It is not a fallback that the
    new solver "degrades to": it is the correct layout for two or three short comparisons,
    and replacing it with a solver would move five existing figures on pages nobody asked to
    change. The branch is decided by the node count, stated as a constant, and stamped on
    every node as `layoutMethod: 'grid'`.
    """
    x0, y0, w, h = box
    columns = max(1, min(count, 3))
    rows = max(1, math.ceil(count / columns))
    label_w = max((measure_label(index)[0] for index in range(count)), default=0.0)
    label_h = max((measure_label(index)[1] for index in range(count)), default=12.0)
    d_max = float(diameter_cap)
    pitch_x = max(d_max * 1.28, label_w + 18.0)
    pitch_y = max(d_max * 1.05, d_max + label_h * 2.4)
    used_w = pitch_x * (columns - 1) + d_max
    used_h = pitch_y * (rows - 1) + d_max + label_h * 2.0
    if used_w > w or used_h > h:
        shrink = min(w / max(used_w, 1e-6), h / max(used_h, 1e-6))
        d_max *= shrink
        pitch_x *= shrink
        pitch_y *= shrink
    left = x0 + (w - (pitch_x * (columns - 1) + d_max)) / 2.0
    top_y = y0 + max(0.0, (h - (pitch_y * (rows - 1) + d_max + label_h * 2.0)) / 2.0)
    centers, diameters, labels = [], [], []
    for index in range(count):
        row, col = divmod(index, columns)
        cx = left + d_max / 2 + col * pitch_x
        cy = top_y + d_max / 2 + row * pitch_y
        centers.append((cx, cy))
        d_min = max(12.0, d_max * 0.26)
        diameters.append(max(d_min, d_max * math.sqrt(weights[index] / top)))
        lw, lh = measure_label(index)
        own = max(pitch_x - 6.0, lw, 24.0)
        labels.append({'index': index, 'anchor': 'below',
                       'x': round(cx - own / 2, 2), 'y': round(cy + diameters[-1] / 2 + 5.0, 2),
                       'w': round(own, 2), 'h': round(lh, 2)})
    return {
        'centers': _round_points(centers),
        'diameters': [round(value, 3) for value in diameters],
        'labels': labels,
        'anchors': ['below'] * count,
        'method': 'grid',
        'seed': int(seed),
        'passes': 0,
        'gap': round(_min_pair_distance(centers) or 0.0, 3),
        'labelCollisions': [],
        'edgeCrossings': [],
        'solved': False,
    }


def _edges(links, count) -> list[tuple[int, int]]:
    out = []
    for link in links or []:
        try:
            a = int(link.get('from'))
            b = int(link.get('to'))
        except (TypeError, ValueError):
            continue
        if not (0 <= a < count and 0 <= b < count) or a == b:
            continue
        out.append((a, b))
    return out


def _layers(count: int, edges) -> list[int]:
    """Longest-path layering, bounded so a cycle cannot loop.

    ``count`` passes is the longest path a graph of ``count`` nodes can have; running exactly
    that many and stopping is the difference between "handles cycles" and "hangs on one".
    """
    layer = [0] * count
    for _ in range(count):
        changed = False
        for a, b in edges:
            if layer[b] < layer[a] + 1:
                layer[b] = layer[a] + 1
                changed = True
        if not changed:
            break
    low = min(layer) if layer else 0
    return [value - low for value in layer]


def _seed_positions(count, layers, edges, box) -> list[tuple[float, float]]:
    """One column per layer, nodes spread down it, unconnected nodes on the shortest column."""
    x0, y0, w, h = box
    columns = max(layers) + 1 if layers else 1
    connected = {a for a, _ in edges} | {b for _, b in edges}
    columns_of: dict[int, list[int]] = {index: [] for index in range(columns)}
    for index in range(count):
        columns_of[min(layers[index], columns - 1)].append(index)
    for index in range(count):
        if index in connected:
            continue
        thinnest = min(range(columns), key=lambda key: (len(columns_of[key]), key))
        columns_of[thinnest].append(index)
        columns_of[thinnest].sort()
    step = w / max(1, columns)
    centers = [(0.0, 0.0)] * count
    for column, members in columns_of.items():
        cx = x0 + step * (column + 0.5)
        for position, index in enumerate(members):
            cy = y0 + h * (position + 1) / (len(members) + 1)
            centers[index] = (cx, cy)
    return centers


def _initial_clearance(count, layers, w, h, diameter_cap) -> float:
    columns = max(layers) + 1 if layers else 1
    tallest = max((sum(1 for value in layers if value == column)
                   for column in range(columns)), default=1)
    return max(28.0, min(w / max(1, columns), h / max(1, tallest)) * 0.72,
               float(diameter_cap) * 0.55)


def _relax(centers, edges, box, min_sep, passes) -> list[tuple[float, float]]:
    """Push overlapping pairs apart, pull over-stretched links together, clamp to the box.

    Deterministic in the strong sense: no RNG, fixed iteration order, rounding every pass.
    The rounding is not cosmetic — it is what stops a floating-point difference in the
    measurement layer from becoming a visible difference in the figure.
    """
    x0, y0, w, h = box
    points = [(float(px), float(py)) for px, py in centers]
    margin = min_sep * 0.5
    target = min_sep * 1.45
    for _ in range(max(1, int(passes))):
        for i in range(len(points)):
            for j in range(i + 1, len(points)):
                ax, ay = points[i]
                bx, by = points[j]
                dx, dy = bx - ax, by - ay
                distance = math.hypot(dx, dy)
                if distance < 1e-6:
                    # Two nodes at one point: separate them along x by a fixed amount, so even
                    # the degenerate case is reproducible.
                    dx, dy, distance = 1.0, 0.0, 1.0
                if distance < min_sep:
                    push = (min_sep - distance) / 2.0
                    ux, uy = dx / distance, dy / distance
                    points[i] = (ax - ux * push, ay - uy * push)
                    points[j] = (bx + ux * push, by + uy * push)
        for a, b in edges:
            ax, ay = points[a]
            bx, by = points[b]
            dx, dy = bx - ax, by - ay
            distance = math.hypot(dx, dy)
            if distance <= target or distance < 1e-6:
                continue
            pull = 0.16 * (distance - target) / 2.0
            ux, uy = dx / distance, dy / distance
            points[a] = (ax + ux * pull, ay + uy * pull)
            points[b] = (bx - ux * pull, by - uy * pull)
        points = [(round(min(max(px, x0 + margin), x0 + w - margin), 3),
                   round(min(max(py, y0 + margin), y0 + h - margin), 3))
                  for px, py in points]
    return points


def _min_pair_distance(points) -> float | None:
    best = None
    for i in range(len(points)):
        for j in range(i + 1, len(points)):
            distance = math.hypot(points[j][0] - points[i][0], points[j][1] - points[i][1])
            best = distance if best is None else min(best, distance)
    return best


def _round_points(points) -> list[dict]:
    return [{'x': round(px, 2), 'y': round(py, 2)} for px, py in points]


def _place_labels(count, centers, diameters, edges, box, measure_label, *, seed) -> dict:
    """Eight candidates per label, scored, in a fixed order.

    The order is the largest disc first, then the node index — a big disc's label is the one a
    reader needs, so it gets first choice of position. Ties are common (two empty candidates
    both score zero), so the preference term breaks them towards 'below', and the candidate
    list is rotated by the seed so that a figure does not place every label the same way.
    """
    x0, y0, w, h = box
    order = sorted(range(count), key=lambda index: (-diameters[index], index))
    rotation = int(seed) % len(ANCHORS)
    candidates = ANCHORS[rotation:] + ANCHORS[:rotation]
    boxes: list[dict | None] = [None] * count
    placed: list[dict] = []
    for index in order:
        lw, lh = measure_label(index)
        # **The box is never narrower than the measure plus its own slack.** A label set at
        # `tracking=1.0` measures a point per glyph wider than the string with none, and the
        # audit's overflow test compares the *set* line against the box. So the solver asks
        # for the wide measure and adds two points: the honest case (`fit: 'grow'`, no wrap)
        # then cannot overflow, and the only way to overflow is a page whose own text is
        # longer than the figure can hold — which is an editorial problem, reported as one.
        lw = lw + 2.0
        cx, cy = centers[index]
        radius = diameters[index] / 2.0
        best = None
        for rank, (name, ux, uy) in enumerate(candidates):
            # **Both a near and a far ring per anchor.** Eight anchors at one distance is
            # eight candidates, and a node in the middle of a chain can have an edge crossing
            # all eight — the 8-node chain in the self-check did exactly that, one crossing
            # that no anchor avoided. The far ring is the same direction at 2.4 radii, which
            # is where a label goes when its mark has edges on every near side.
            for ring, distance in enumerate((radius + LABEL_PAD, radius * 2.4 + LABEL_PAD)):
                bx = cx + ux * distance - lw / 2.0
                by = cy + uy * distance - lh / 2.0
                candidate = {'index': index, 'anchor': name,
                             'x': round(bx, 2), 'y': round(by, 2),
                             'w': round(lw, 2), 'h': round(lh, 2)}
                score = _score(candidate, placed, edges, centers, diameters, box, rank + ring)
                if best is None or score < best[0]:
                    best = (score, candidate)
        boxes[index] = best[1]
        placed.append(best[1])
    collisions, crossings = _audit_labels(boxes, edges, centers, diameters, w, h)
    return {'boxes': [box for box in boxes if box], 'anchors':
            [box['anchor'] for box in boxes if box], 'collisions': collisions,
            'crossings': crossings}


def _score(candidate, placed, edges, centers, diameters, box, rank) -> float:
    x0, y0, w, h = box
    score = rank * PENALTY_PREFERENCE
    if (candidate['x'] < x0 - 0.5 or candidate['y'] < y0 - 0.5
            or candidate['x'] + candidate['w'] > x0 + w + 0.5
            or candidate['y'] + candidate['h'] > y0 + h + 0.5):
        score += PENALTY_OUTSIDE
    for other in placed:
        overlap = _box_overlap(candidate, other)
        if overlap > 0:
            score += PENALTY_COLLISION + overlap
    for a, b in edges:
        for endpoint in (a, b):
            ax, ay = centers[endpoint]
            radius = diameters[endpoint] / 2.0
            if _segment_hits_box(ax, ay, ax, ay, candidate):
                continue
            # The edge is drawn from disc edge to disc edge; a label under its own disc is not
            # crossing the edge that leaves that disc unless the edge passes *through* the box.
            other = b if endpoint == a else a
            bx, by = centers[other]
            if _segment_hits_box(ax, ay, bx, by, candidate, skip=radius * 0.98):
                score += PENALTY_CROSSING
    return score


def _box_overlap(first, second) -> float:
    dx = min(first['x'] + first['w'], second['x'] + second['w']) - max(first['x'], second['x'])
    dy = min(first['y'] + first['h'], second['y'] + second['h']) - max(first['y'], second['y'])
    if dx <= 1.0 or dy <= 1.0:
        return 0.0
    return dx * dy


def _segment_hits_box(x1, y1, x2, y2, box, *, skip: float = 0.0) -> bool:
    """Liang–Barsky clip of the segment against the box, shrunk by ``skip`` at both ends."""
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length < 1e-9:
        return False
    ux, uy = dx / length, dy / length
    sx, sy = x1 + ux * skip, y1 + uy * skip
    ex, ey = x2 - ux * skip, y2 - uy * skip
    dx, dy = ex - sx, ey - sy
    t0, t1 = 0.0, 1.0
    left, right = box['x'], box['x'] + box['w']
    top, bottom = box['y'], box['y'] + box['h']
    for p, q in ((-dx, sx - left), (dx, right - sx), (-dy, sy - top), (dy, bottom - sy)):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return True


def _audit_labels(boxes, edges, centers, diameters, w, h):
    """The two readings the layout is judged by, taken from what it produced."""
    collisions = []
    live = [box for box in boxes if box]
    for i, first in enumerate(live):
        for second in live[i + 1:]:
            overlap = _box_overlap(first, second)
            if overlap > 0:
                collisions.append({'a': first['index'], 'b': second['index'],
                                   'area': round(overlap, 1)})
    crossings = []
    for a, b in edges:
        for box in live:
            radius_a = diameters[a] / 2.0
            if _segment_hits_box(centers[a][0], centers[a][1],
                                 centers[b][0], centers[b][1], box, skip=radius_a * 0.98):
                crossings.append({'edge': [a, b], 'label': box['index']})
                break
    return collisions, crossings


def reproducible(count, weights, links, box, measure_label, **kwargs) -> dict:
    """Solve twice and compare — the measurement behind the word "可复算".

    A layout that claims reproducibility has to be *shown* to reproduce. This is the function
    the self-check calls: it solves the same input twice in one process and compares the two
    results as JSON, which also catches a stray `set` iteration or a dict ordering dependence
    that a second process might not.
    """
    import json

    first = solve(count, weights, links, box, measure_label, **kwargs)
    second = solve(count, weights, links, box, measure_label, **kwargs)
    return {
        'equal': json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True),
        'layout': first,
    }
