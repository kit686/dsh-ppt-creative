"""dsh-ppt-creative engine: material -> content graph -> art direction ->
editable PPTX -> real render -> visual / consistency / creativity / preservation."""

from .scene import Spec, SpecError, load_spec, Dna, Page, Element, CANVAS_W, CANVAS_H
from .content import (
    ContentGraph, ContentError, Node, Source, load_content, read_material,
    build_coverage, page_text,
)
from .compose import compose, STRATEGIES
from .builder import build, validate_drawingml
from .render import render, RenderUnavailable, available_renderers
from .audit import audit, write_report
from .layout import analyse_spec, resolve_page, analyse
from .measure import available_families, text_width

from . import imageplan, typeart  # noqa: F401

__all__ = [
    'Spec', 'SpecError', 'load_spec', 'Dna', 'Page', 'Element',
    'CANVAS_W', 'CANVAS_H',
    'ContentGraph', 'ContentError', 'Node', 'Source', 'load_content',
    'read_material', 'build_coverage', 'page_text',
    'compose', 'STRATEGIES',
    'build', 'validate_drawingml', 'render', 'RenderUnavailable',
    'available_renderers',
    'audit', 'write_report', 'analyse_spec', 'resolve_page', 'analyse',
    'available_families', 'text_width',
    'typeart', 'imageplan',
]

__version__ = '1.0.0'
