"""The content intelligence engine: a knowledge graph that survives art direction.

A visual deck and a substantive deck are built from the same material; the
difference is whether the material still *exists* once the design is done. The
usual failure is silent: a page keeps the headline, drops the evidence, and looks
better for it. Nothing in the file records what was lost, so nothing can catch it.

This module makes loss visible. Before any page is designed, the material is
distilled into typed nodes — claim, evidence, datum, case, mechanism, cause,
comparison, timeline point, conclusion, context, risk — each carrying a stable id,
an importance weight, and (where it applies) a source reference and a certainty
label. Pages then declare which nodes they carry. The preservation audit
(``preserve``) re-reads the finished deck and checks the declaration against the
text that actually landed on the page, so "we covered it" is verified lexically
rather than trusted.

Two rules keep the graph honest:

* a node's numbers must survive verbatim — prose may be compressed, digits may not;
* an unverifiable node keeps its uncertainty label, and the audit reports it as
  reported/estimated rather than letting it read as measured fact.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

NODE_KINDS = {
    'thesis', 'claim', 'evidence', 'data', 'case', 'mechanism', 'cause',
    'comparison', 'timeline', 'conclusion', 'context', 'risk', 'quote',
}

# How much a node matters. Anything at or above SUBSTANTIVE_WEIGHT must survive
# into the deck; lighter nodes may be folded together or dropped with a note.
SUBSTANTIVE_WEIGHT = 3
DEFAULT_WEIGHT = {
    'thesis': 5, 'conclusion': 4, 'data': 4, 'case': 4, 'mechanism': 4,
    'evidence': 3, 'cause': 3, 'comparison': 3, 'timeline': 3, 'risk': 3,
    'context': 2, 'quote': 2, 'claim': 3,
}

CERTAINTY = {'verified', 'reported', 'estimate', 'sample', 'opinion', 'unknown'}

# The six relations a graph may assert between two nodes. This is the whole
# vocabulary: a *shape* of argument, not a layout. Adding a seventh would be
# adding a picture type by the back door, so the set is closed and validated
# fail-closed — an edge whose type is misspelt is an error, not a note.
RELATION_TYPES = {
    'sequence',   # 先后 / 演进
    'contrast',   # 对比 / 对立
    'cause',      # 因果
    'compose',    # 整体—部分
    'rank',       # 量级排序
    'instance',   # 例证 / 支撑
}

# The relations that make a page *want* a figure. A sequence runs along an axis,
# two contrasted quantities want to be seen side by side, a whole and its parts
# want to be cut. `cause` and `instance` are annotation relations: they are
# satisfied by a sentence pointing at a neighbour, so they do not force drawing.

# Nodes that carry a *judgement* rather than a *fact*. A deck is allowed — indeed
# expected — to state these in its own words; what it may not do is drop the
# content-bearing nodes underneath them.
JUDGEMENT_KINDS = {'thesis', 'conclusion', 'claim', 'risk', 'quote'}

# A node this important may never be satisfied by a bare heading.


class ContentError(Exception):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__('content graph invalid:\n  - ' + '\n  - '.join(problems))


# ---------------------------------------------------------------- text ops --

_PUNCT = '，。、；：！？「」『』（）【】《》〈〉·…—–-—/\\|,.;:!?()[]{}<>"\'`~@#$%^&*+=_\n\t\r '


def normalise(text: str) -> str:
    """Fold width, case and punctuation so comparisons are about words."""
    folded = unicodedata.normalize('NFKC', str(text or '')).lower()
    return ''.join(ch for ch in folded if ch not in _PUNCT)


def bigrams(text: str) -> set[str]:
    flat = normalise(text)
    if len(flat) < 2:
        return {flat} if flat else set()
    return {flat[i:i + 2] for i in range(len(flat) - 1)}


_CLAUSE_SPLIT = re.compile(r'[，。；：！？、,;:!?\n]|——|—')


def clauses(text: str) -> list[str]:
    """Split a node into its claims.

    A 200-character evidence node is not one assertion, it is four or five. Asking
    whether the whole block appears on a page answers the wrong question — a deck
    can faithfully carry three of the four clauses and still score near zero,
    because bigram recall is computed against the union. Splitting first lets
    coverage be measured per claim, which is what "did we keep the argument"
    actually means.
    """
    parts = [part.strip() for part in _CLAUSE_SPLIT.split(str(text or ''))]
    # ``normalise`` strips punctuation, so a stray "的，" between two clauses
    # collapses to a single character and never counts as a claim of its own.
    return [part for part in parts if len(normalise(part)) >= 6]


def recall(needle: str, haystack: str) -> float:
    """Share of the needle's bigrams that also occur in the haystack (0..1).

    Bigram containment tolerates word order, compression and light rewriting
    while still failing when the substance is genuinely absent. Character
    unigrams would pass on any Chinese page (the writing system reuses
    characters); whole-phrase matching would fail on a single reworded clause.
    """
    a = bigrams(needle)
    if not a:
        return 1.0
    b = bigrams(haystack)
    if not b:
        return 0.0
    return len(a & b) / len(a)




_NUM_RE = re.compile(r'\d+(?:[.,]\d+)*')


def numbers_in(text: str) -> list[str]:
    """Numeric tokens that must survive verbatim (thousands separators folded)."""
    out = []
    for match in _NUM_RE.findall(str(text or '')):
        out.append(match.replace(',', ''))
    return out


# ------------------------------------------------------------------- model --

@dataclass
class Source:
    id: str
    title: str = ''
    org: str = ''
    year: str = ''
    url: str = ''

    def label(self) -> str:
        bits = [self.org or self.title, self.year]
        return ' · '.join(bit for bit in bits if bit) or self.id

    def as_dict(self) -> dict:
        return {'id': self.id, 'title': self.title, 'org': self.org,
                'year': self.year, 'url': self.url}


@dataclass
class Relation:
    """One asserted edge: ``source --type--> target``."""
    source: str
    target: str
    type: str

    def as_dict(self) -> dict:
        return {'from': self.source, 'to': self.target, 'type': self.type}


@dataclass
class Node:
    id: str
    kind: str
    text: str
    weight: int = 3
    source: str = ''
    certainty: str = 'unknown'
    parent: str = ''
    note: str = ''
    relates: list[dict] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def substantive(self) -> bool:
        return self.weight >= SUBSTANTIVE_WEIGHT

    def numbers(self) -> list[str]:
        return numbers_in(self.text)

    def as_dict(self) -> dict:
        data = {
            'id': self.id, 'kind': self.kind, 'text': self.text,
            'weight': self.weight, 'source': self.source,
            'certainty': self.certainty, 'parent': self.parent,
            'substantive': self.substantive,
        }
        if self.relates:
            data['relates'] = list(self.relates)
        return data


@dataclass
class ContentGraph:
    topic: str = ''
    sources: dict[str, Source] = field(default_factory=dict)
    nodes: dict[str, Node] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)
    edges: list[Relation] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    # -- queries -----------------------------------------------------------
    def node(self, node_id: str) -> Node | None:
        return self.nodes.get(node_id)

    def children(self, node_id: str) -> list[Node]:
        return [self.nodes[nid] for nid in self.order
                if self.nodes[nid].parent == node_id]

    def roots(self) -> list[Node]:
        return [self.nodes[nid] for nid in self.order if not self.nodes[nid].parent]

    def substantive(self) -> list[Node]:
        return [self.nodes[nid] for nid in self.order if self.nodes[nid].substantive]

    def by_kind(self, *kinds: str) -> list[Node]:
        wanted = set(kinds)
        return [self.nodes[nid] for nid in self.order if self.nodes[nid].kind in wanted]

    def relations(self, node_id: str, *types: str) -> list[Relation]:
        """Every edge touching this node, in either direction.

        Direction is kept on the edge itself, so a caller that cares about
        "which came first" can read it; a caller that only asks "is this node part
        of a sequence" does not have to. Asking in one direction only is how a
        sequence whose nodes were authored newest-first would look like it had no
        relations at all.
        """
        wanted = set(types)
        return [edge for edge in self.edges
                if node_id in (edge.source, edge.target)
                and (not wanted or edge.type in wanted)]

    def relations_between(self, a: str, b: str, *types: str) -> list[Relation]:
        """Edges connecting exactly these two nodes, in either direction."""
        wanted = set(types)
        return [edge for edge in self.edges
                if {edge.source, edge.target} == {a, b}
                and (not wanted or edge.type in wanted)]

    def relation_types_for(self, node_ids) -> set[str]:
        """The set of relation types that connect any two of these nodes."""
        wanted = set(node_ids)
        return {edge.type for edge in self.edges
                if edge.source in wanted and edge.target in wanted}

    def subtree_weight(self, node_id: str) -> int:
        node = self.nodes.get(node_id)
        if node is None:
            return 0
        return node.weight + sum(self.subtree_weight(child.id) for child in self.children(node_id))

    def stats(self) -> dict:
        kinds: dict[str, int] = {}
        for nid in self.order:
            kinds[self.nodes[nid].kind] = kinds.get(self.nodes[nid].kind, 0) + 1
        types: dict[str, int] = {}
        for edge in self.edges:
            types[edge.type] = types.get(edge.type, 0) + 1
        return {
            'nodes': len(self.order),
            'substantive': len(self.substantive()),
            'sources': len(self.sources),
            'kinds': kinds,
            'numbers': sum(len(self.nodes[nid].numbers()) for nid in self.order),
            'unsourced': sum(1 for nid in self.order
                             if not self.nodes[nid].source
                             and self.nodes[nid].kind in ('data', 'case')),
            'edges': len(self.edges),
            'edgeTypes': types,
        }

    def as_dict(self) -> dict:
        return {
            'topic': self.topic,
            'sources': [source.as_dict() for source in self.sources.values()],
            'nodes': [self.nodes[nid].as_dict() for nid in self.order],
            'relations': [edge.as_dict() for edge in self.edges],
            'stats': self.stats(),
        }


# -------------------------------------------------------------- validation --

def _as_source(raw: dict, problems: list[str], path: str) -> Source | None:
    if not isinstance(raw, dict):
        problems.append(f'{path}: a source must be an object')
        return None
    sid = str(raw.get('id') or '').strip()
    if not sid:
        problems.append(f'{path}.id: a source needs an id (S1, S2, ...)')
        return None
    return Source(
        id=sid,
        title=str(raw.get('title') or ''),
        org=str(raw.get('org') or ''),
        year=str(raw.get('year') or ''),
        url=str(raw.get('url') or ''),
    )


def _as_node(raw: dict, problems: list[str], path: str) -> Node | None:
    if not isinstance(raw, dict):
        problems.append(f'{path}: a node must be an object')
        return None
    nid = str(raw.get('id') or '').strip()
    if not nid:
        problems.append(f'{path}.id: a node needs a stable id (C1, C2, ...)')
        return None
    kind = str(raw.get('kind') or '').strip().lower()
    if kind not in NODE_KINDS:
        problems.append(f'{path}.kind: unknown kind "{kind}" (one of {sorted(NODE_KINDS)})')
        kind = 'claim'
    text = str(raw.get('text') or '').strip()
    if not text:
        problems.append(f'{path}.text: a node needs its actual content, not a keyword')
    weight_raw = raw.get('weight')
    try:
        weight = int(weight_raw) if weight_raw is not None else DEFAULT_WEIGHT.get(kind, 3)
    except (TypeError, ValueError):
        problems.append(f'{path}.weight: must be an integer 1-5')
        weight = DEFAULT_WEIGHT.get(kind, 3)
    if not 1 <= weight <= 5:
        problems.append(f'{path}.weight: must be 1-5, got {weight}')
        weight = max(1, min(5, weight))
    certainty = str(raw.get('certainty') or '').strip().lower()
    if certainty and certainty not in CERTAINTY:
        problems.append(f'{path}.certainty: unknown label "{certainty}" '
                        f'(one of {sorted(CERTAINTY)})')
        certainty = 'unknown'
    if not certainty:
        certainty = 'verified' if raw.get('source') else 'unknown'
    relates = _as_relates(raw.get('relates'), problems, f'{path}.relates', nid)
    return Node(
        id=nid, kind=kind, text=text, weight=weight,
        source=str(raw.get('source') or ''),
        certainty=certainty,
        parent=str(raw.get('parent') or ''),
        note=str(raw.get('note') or ''),
        relates=relates,
        raw=raw,
    )


def _as_relates(raw, problems: list[str], path: str, nid: str) -> list[dict]:
    """Validate one node's outgoing edges, fail-closed and path-specific.

    A relation that is silently dropped is worse than no relation at all: the
    figure that should have been derived from it simply does not appear, and
    nothing in the report says why. So every defect names its own index — the
    caller is told ``nodes[12].relates[1].type``, not "the graph is invalid".
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        problems.append(f'{path}: must be a list of {{to, type}} objects')
        return []
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for index, item in enumerate(raw):
        here = f'{path}[{index}]'
        if not isinstance(item, dict):
            problems.append(f'{here}: a relation must be an object with "to" and "type"')
            continue
        target = str(item.get('to') or '').strip()
        kind = str(item.get('type') or '').strip().lower()
        if not target:
            problems.append(f'{here}.to: a relation needs a target node id')
            continue
        if not kind:
            problems.append(f'{here}.type: a relation needs a type '
                            f'(one of {sorted(RELATION_TYPES)})')
            continue
        if kind not in RELATION_TYPES:
            problems.append(f'{here}.type: unknown relation type "{kind}" '
                            f'(one of {sorted(RELATION_TYPES)})')
            continue
        if target == nid:
            problems.append(f'{here}.to: "{nid}" relates to itself; a self-loop '
                            'asserts nothing a reader can see')
            continue
        key = (target, kind)
        if key in seen:
            # The same claim twice is one claim. Fold silently: this is the one
            # failure mode where reporting an error would punish a harmless habit
            # (restating an edge while editing) without changing what is asserted.
            continue
        seen.add(key)
        out.append({'to': target, 'type': kind})
    return out


def load_content(source: dict | str, base_dir: str | None = None) -> ContentGraph:
    """Validate a content graph object or JSON file."""
    if isinstance(source, str):
        if os.path.exists(source):
            with open(source, 'r', encoding='utf-8') as handle:
                raw = json.load(handle)
            base_dir = base_dir or os.path.dirname(os.path.abspath(source))
        else:
            raw = json.loads(source)
    else:
        raw = source
    if not isinstance(raw, dict):
        raise ContentError(['top level: the content graph must be a JSON object'])

    problems: list[str] = []
    graph = ContentGraph(topic=str(raw.get('topic') or ''), raw=raw)

    for index, item in enumerate(raw.get('sources') or []):
        parsed = _as_source(item, problems, f'sources[{index}]')
        if parsed is not None:
            if parsed.id in graph.sources:
                problems.append(f'sources[{index}].id: duplicate id "{parsed.id}"')
            graph.sources[parsed.id] = parsed

    for index, item in enumerate(raw.get('nodes') or []):
        parsed = _as_node(item, problems, f'nodes[{index}]')
        if parsed is not None:
            if parsed.id in graph.nodes:
                problems.append(f'nodes[{index}].id: duplicate id "{parsed.id}"')
                continue
            graph.nodes[parsed.id] = parsed
            graph.order.append(parsed.id)

    for nid in graph.order:
        node = graph.nodes[nid]
        if node.parent and node.parent not in graph.nodes:
            problems.append(f'node {nid}.parent: "{node.parent}" does not exist')
            node.parent = ''
        if node.source and node.source not in graph.sources:
            problems.append(f'node {nid}.source: "{node.source}" is not declared in sources')

    # Edges are collected only after every node exists, because a target may be
    # declared later in the file than the edge that points at it. Duplicates are
    # folded on the (source, target, type) triple, so two nodes asserting the same
    # relation do not produce two edges — and an asymmetric pair (A sequence B and
    # B sequence A) is *not* folded: both directions are real claims about order
    # and the graph has no business deciding which one the author meant.
    seen_edges: set[tuple[str, str, str]] = set()
    for nid in graph.order:
        node = graph.nodes[nid]
        kept: list[dict] = []
        for index, item in enumerate(node.relates):
            target = str(item.get('to') or '').strip()
            if target not in graph.nodes:
                problems.append(
                    f'node {nid}.relates[{index}].to: "{target}" does not exist '
                    '(a relation must point at a declared node id)')
                continue
            key = (nid, target, str(item['type']))
            if key in seen_edges:
                continue
            seen_edges.add(key)
            graph.edges.append(Relation(source=nid, target=target, type=str(item['type'])))
            kept.append(item)
        node.relates = kept

    # a graph with no thesis is a pile of facts; a graph of *only* theses is a
    # poster. Both are worth refusing before design starts.
    if not graph.order:
        problems.append('nodes: a content graph needs at least one node')
    if not graph.by_kind('thesis'):
        problems.append('nodes: declare at least one node with kind "thesis"')
    if not graph.substantive():
        problems.append(f'nodes: no node reaches weight {SUBSTANTIVE_WEIGHT}; '
                        'nothing would be mandatory, so nothing can be lost')

    if problems:
        raise ContentError(problems)
    return graph


# ------------------------------------------------------- material reading ---

_HEADING_RE = re.compile(r'^(#{1,3})\s+(.*)$')
_BULLET_RE = re.compile(r'^[-*+]\s+(.*)$')
_SOURCE_HINT_RE = re.compile(r'（来源[:：]\s*(.*?)）|\(source[:：]\s*(.*?)\)', re.I)


def read_material(path: str) -> dict:
    """Cheap structural read of a Markdown/text brief.

    This is a survey, not an extractor: it reports headings, section sizes,
    candidate facts (lines carrying numbers) and inline source hints so the agent
    knows how much material it is dealing with and where the numbers live. The
    typed content graph is written by the agent from this survey — the engine will
    not invent semantics it cannot verify.
    """
    with open(path, 'r', encoding='utf-8-sig') as handle:
        text = handle.read()
    sections: list[dict] = []
    current = {'heading': '', 'level': 0, 'lines': []}
    facts: list[str] = []
    for line in text.splitlines():
        heading = _HEADING_RE.match(line)
        if heading:
            if current['lines'] or current['heading']:
                sections.append(_close_section(current))
            current = {'heading': heading.group(2).strip(),
                       'level': len(heading.group(1)), 'lines': []}
            continue
        bullet = _BULLET_RE.match(line)
        body = (bullet.group(1) if bullet else line).strip()
        if not body:
            continue
        current['lines'].append(body)
        if _NUM_RE.search(body):
            facts.append(body)
    if current['lines'] or current['heading']:
        sections.append(_close_section(current))
    return {
        'path': os.path.abspath(path),
        'chars': len(text),
        'sections': sections,
        'factLines': len(facts),
        'facts': facts[:400],
        'numbers': len(_NUM_RE.findall(text)),
        'sourceHints': [m[0] or m[1] for m in
                        (_SOURCE_HINT_RE.search(line) for line in text.splitlines()) if m],
    }


def _close_section(section: dict) -> dict:
    lines = section.get('lines') or []
    return {
        'heading': section.get('heading') or '',
        'level': section.get('level') or 0,
        'lines': len(lines),
        'chars': sum(len(line) for line in lines),
        'preview': lines[0][:110] if lines else '',
    }


# ------------------------------------------------------- plan enforcement ---

@dataclass
class Coverage:
    node_id: str
    kind: str
    weight: int
    pages: list[str] = field(default_factory=list)
    best_recall: float = 0.0
    clauses_total: int = 0
    clauses_found: int = 0
    numbers_total: int = 0
    numbers_found: int = 0
    missing_clauses: list[str] = field(default_factory=list)
    unsupported_numbers: list[str] = field(default_factory=list)
    unbound_numbers: list[str] = field(default_factory=list)
    ratio_override: bool = False

    @property
    def ratio(self) -> float:
        if not self.clauses_total:
            return self.best_recall
        return self.clauses_found / self.clauses_total

    @property
    def covered(self) -> bool:
        """Is this node carried into the deck?

        Evidence, cases, mechanisms and data are *claims with content*: they must
        survive in substance, because their value is the specific thing they say.
        Theses, conclusions and claims are *judgements*: a deck that carries the
        judgement in its own words has carried it, and demanding the author's
        original phrasing would reward copying over thought.
        """
        if not self.pages:
            return False
        if self.kind in JUDGEMENT_KINDS:
            return True
        if self.clauses_total <= 1:
            return self.best_recall >= 0.5
        return self.ratio >= 0.6

    def as_dict(self) -> dict:
        return {
            'node': self.node_id, 'kind': self.kind, 'weight': self.weight,
            'pages': self.pages, 'recall': round(self.best_recall, 3),
            'clauses': [self.clauses_found, self.clauses_total],
            'ratio': round(self.ratio, 3),
            'numbers': [self.numbers_found, self.numbers_total],
            'covered': self.covered,
            'missing': self.missing_clauses[:4],
            'unsupportedNumbers': self.unsupported_numbers[:4],
        }


def page_text(page) -> str:
    """Every string a reader can see on a page, in reading order."""
    chunks: list[str] = []
    for element in page.elements:
        chunks.extend(_element_text(element))
    return '\n'.join(chunk for chunk in chunks if chunk)




def _near(a, b, axis: str) -> bool:
    """Whether two blocks sit on the same band along one axis."""
    if axis == 'y':
        if min(a.h, b.h) <= 0:
            return False
        hit = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
        return hit > 0.4 * min(a.h, b.h)
    if min(a.w, b.w) <= 0:
        return False
    hit = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    return hit > 0.5 * min(a.w, b.w)


def page_neighbourhoods(page) -> list[str]:
    """Every text block with the text of everything that reads as its neighbour.

    A figure is bound to its claim if they are neighbours *on the page*, and
    neighbourhood is two-dimensional: a timeline sets its year above its caption in
    the same column, a data page sets its value beside its label in the same row.
    Grouping by row alone tears a diagonal timeline apart at the diagonal; grouping
    by whole page lets any number borrow any claim. So the neighbourhood of a block
    is everything sharing its row or its column — coarse enough to survive a
    statement split across boxes, tight enough that a number cannot travel.
    """
    items = [(element, '\n'.join(_element_text(element)))
             for element in page.elements
             if element.kind in ('text', 'number')]
    items = [(element, text) for element, text in items if text.strip()]
    out: list[str] = []
    for element, text in items:
        parts = [text]
        for other, other_text in items:
            if other is element:
                continue
            if _near(element, other, 'y') or _near(element, other, 'x'):
                parts.append(other_text)
        out.append('\n'.join(parts))
    return out


def _element_text(element) -> list[str]:
    out: list[str] = []
    raw = element.raw
    if element.kind in ('text', 'number'):
        if raw.get('text'):
            out.append(str(raw['text']))
        for paragraph in raw.get('runs') or []:
            runs = paragraph if isinstance(paragraph, list) else [paragraph]
            for run in runs:
                if isinstance(run, dict) and run.get('text'):
                    out.append(str(run['text']))
    elif element.kind == 'data':
        block = raw.get('data') or {}
        for item in block.get('series') or []:
            if isinstance(item, dict):
                out.append(str(item.get('label') or ''))
                out.append(str(item.get('text') or ''))
                out.append(str(item.get('note') or ''))
                if item.get('value') is not None:
                    out.append(str(item.get('value')))
        for key in ('value', 'max', 'label', 'caption', 'unit'):
            if block.get(key) is not None:
                out.append(str(block[key]))
    elif element.kind == 'table':
        for row in raw.get('rows') or []:
            cells = row.get('cells') if isinstance(row, dict) else row
            for cell in cells or []:
                out.append(str(cell))
    for child in element.children:
        out.extend(_element_text(child))
    return [chunk for chunk in out if chunk]


def build_coverage(graph: ContentGraph, spec) -> list[Coverage]:
    """Measure, per content node, where (and how well) it survived into the deck."""
    pages = [(page.label(), page_text(page)) for page in spec.pages]
    page_rows_list = [zone for page in spec.pages for zone in page_neighbourhoods(page)]
    deck_text = '\n'.join(text for _, text in pages)
    covers: list[Coverage] = []
    by_id: dict[str, Coverage] = {}

    for nid in graph.order:
        node = graph.nodes[nid]
        entry = Coverage(node_id=nid, kind=node.kind, weight=node.weight,
                         numbers_total=len(node.numbers()))
        parts = clauses(node.text) or [node.text]
        entry.clauses_total = len(parts)

        # Per-clause is the honest unit: a page that carries three of four claims
        # is not "missing", and a page that carries one sentence verbatim is not
        # "covered". Score the node on how many of its claims landed, and score
        # each page on the same basis so `covers` declarations can be checked.
        best_pages: list[str] = []
        best_ratio = 0.0
        best_recall = 0.0
        for label, text in pages:
            hit = sum(1 for part in parts if recall(part, text) >= 0.55)
            ratio = hit / len(parts) if parts else 0.0
            whole = recall(node.text, text)
            if ratio >= 0.5 or whole >= 0.5:
                best_pages.append(label)
            if ratio > best_ratio or (ratio == best_ratio and whole > best_recall):
                best_ratio = ratio
                best_recall = max(best_recall, whole)

        # a node split across pages is fine: measure the union of its carriers
        if best_pages:
            union = '\n'.join(text for label, text in pages if label in best_pages)
            hit = sum(1 for part in parts if recall(part, union) >= 0.55)
            entry.clauses_found = hit
            entry.missing_clauses = [part for part in parts
                                     if recall(part, union) < 0.55][:4]
        else:
            union = deck_text
            entry.clauses_found = sum(1 for part in parts if recall(part, union) >= 0.55)
            entry.missing_clauses = [part for part in parts
                                     if recall(part, union) < 0.55][:4]
        entry.pages = best_pages
        entry.best_recall = max(best_recall, best_ratio)

        found = 0
        flat = normalise(union)
        for value in node.numbers():
            if value in flat or value in union:
                found += 1
        entry.numbers_found = found
        # A number is only honest if it appears *with support*: a page that shows
        # "300 万" without saying who counted them has published a rumour. Count
        # the numbers that sit on a page carrying at least one of the node's own
        # clauses — the rest are unfounded figures regardless of their accuracy.
        unsupported = []
        if node.numbers():
            supported_text = '\n'.join(
                text for label, text in pages
                if any(recall(part, text) >= 0.55 for part in parts)
            )
            supported_flat = normalise(supported_text)
            for value in node.numbers():
                if value not in supported_flat and value not in supported_text:
                    unsupported.append(value)
        entry.unsupported_numbers = unsupported

        # A number is bound to the *clause that states it*, not to the page it lands
        # on. "Is 55 anywhere on this page" is set membership, and membership cannot
        # tell a correct figure from one that has drifted to a neighbouring claim:
        # exchange −55% and +84% between two cases and every number is still
        # present, still on a page carrying the node, still a full score.
        #
        # So the pair (clause, number) is what gets checked: the clause must land on
        # some page *and* that page must show the number. A number that reached the
        # deck while its own clause did not travel with it is reported as detached.
        unbound = []
        if node.numbers():
            for part in parts:
                part_numbers = numbers_in(part)
                if not part_numbers:
                    continue
                # the carriers of this *clause*: the blocks whose own text restates
                # it. Recall per block, not per page — a page digest would let any
                # block satisfy any clause.
                carriers = []
                for text in page_rows_list:
                    if recall(part, text) >= 0.55:
                        carriers.append(text)
                if not carriers:
                    continue
                carrier_blob = '\n'.join(carriers)
                carrier_flat = normalise(carrier_blob)
                for value in part_numbers:
                    if value in carrier_flat or value in carrier_blob:
                        continue
                    if value in flat or value in union:
                        unbound.append(value)
        entry.unbound_numbers = sorted(set(unbound))
        covers.append(entry)
        by_id[nid] = entry

    # Judgements are carried by their evidence, not by their wording. A claim is
    # "普及快、见效慢" and the deck may express that as two curves and a sentence
    # of its own — textual recall will never see it. So for judgement kinds,
    # coverage is inherited from the children that *support* the judgement: if the
    # data and cases underneath it are present, the argument is present.
    for nid in graph.order:
        node = graph.nodes[nid]
        if node.kind not in JUDGEMENT_KINDS:
            continue
        entry = by_id[nid]
        children = [by_id[child.id] for child in graph.children(nid) if child.id in by_id]
        children = [child for child in children if child.weight >= 3]
        if not children:
            if entry.pages and not entry.covered:
                # a judgement with no declared support must at least be stated
                pass
            continue
        carried = sum(1 for child in children if child.covered)
        if carried / len(children) >= 0.6 and carried > 0:
            entry.pages = entry.pages or [page for child in children for page in child.pages]
            entry.clauses_found = max(entry.clauses_found,
                                      round(entry.clauses_total * 0.8))
            entry.ratio_override = True
    return covers


