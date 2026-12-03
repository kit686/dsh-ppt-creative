"""Page rendering: real pixels, from the real file.

The audit engine is not allowed to judge a deck by reading its XML.  This module
turns the saved ``.pptx`` into one PNG per page plus a contact sheet, using
whatever office renderer the machine actually has:

1. ``powerpoint`` — Microsoft PowerPoint via COM. Highest fidelity: it is the
   same layout engine the audience will open the file with.
2. ``libreoffice`` — headless conversion to PDF, then a rasteriser
   (``pypdfium2`` / ``pdftoppm`` / ``mutool``).

The renderer that ran is reported with the result.  When neither exists the
module raises ``RenderUnavailable`` with the installable remedies, so the caller
can say plainly that visual review did not happen instead of guessing.
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field

from PIL import Image

Image.MAX_IMAGE_PIXELS = None

DEFAULT_WIDTH = 1600
DEFAULT_HEIGHT = 900


class RenderUnavailable(RuntimeError):
    """No office renderer could be found on this machine."""


@dataclass
class RenderResult:
    renderer: str
    pages: list[str] = field(default_factory=list)
    thumbnails: list[str] = field(default_factory=list)
    contact_sheet: str = ''
    width: int = DEFAULT_WIDTH
    height: int = DEFAULT_HEIGHT
    elapsed: float = 0.0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            'renderer': self.renderer,
            'pages': self.pages,
            'thumbnails': self.thumbnails,
            'contactSheet': self.contact_sheet,
            'pageCount': len(self.pages),
            'size': [self.width, self.height],
            'elapsedSeconds': round(self.elapsed, 2),
            'notes': self.notes,
        }


# ---------------------------------------------------------------- probing --

_PPT_CACHE: dict = {}


def _which(*names: str) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def _soffice() -> str | None:
    candidates = [
        _which('soffice', 'soffice.exe', 'libreoffice'),
        r'C:\Program Files\LibreOffice\program\soffice.exe',
        r'C:\Program Files (x86)\LibreOffice\program\soffice.exe',
        os.path.expanduser(r'~\.local\libreoffice\program\soffice.exe'),
        '/Applications/LibreOffice.app/Contents/MacOS/soffice',
        '/usr/bin/soffice',
        '/usr/local/bin/soffice',
        '/opt/libreoffice/program/soffice',
    ]
    for candidate in candidates:
        if candidate and os.path.exists(candidate):
            return candidate
    return None


def _powershell() -> str | None:
    return _which('powershell.exe', 'powershell', 'pwsh.exe', 'pwsh')


def powerpoint_available() -> bool:
    if 'pp' in _PPT_CACHE:
        return _PPT_CACHE['pp']
    if os.name != 'nt':
        _PPT_CACHE['pp'] = False
        return False
    shell = _powershell()
    if not shell:
        _PPT_CACHE['pp'] = False
        return False
    script = (
        "$ErrorActionPreference='Stop';"
        "try{$app=New-Object -ComObject PowerPoint.Application;"
        "$null=$app.Version; $app.Quit(); Write-Output 'OK'}"
        "catch{Write-Output 'NO'}"
    )
    try:
        proc = subprocess.run([shell, '-NoProfile', '-NonInteractive', '-Command', script],
                              capture_output=True, text=True, timeout=90)
        ok = 'OK' in (proc.stdout or '')
    except Exception:
        ok = False
    _PPT_CACHE['pp'] = ok
    return ok


def _pdf_rasteriser():
    """Return a callable (pdf_path, out_dir, width) -> [png paths]."""
    try:
        import pypdfium2  # type: ignore

        def _pdfium(pdf_path, out_dir, width):
            paths = []
            document = pypdfium2.PdfDocument(pdf_path)
            try:
                for index in range(len(document)):
                    page = document[index]
                    scale = width / page.get_width()
                    bitmap = page.render(scale=scale)
                    image = bitmap.to_pil()
                    path = os.path.join(out_dir, f'page-{index + 1:02d}.png')
                    image.save(path)
                    paths.append(path)
                    page.close()
            finally:
                document.close()
            return paths

        return ('pypdfium2', _pdfium)
    except Exception:
        pass

    if _which('pdftoppm'):
        def _poppler(pdf_path, out_dir, width):
            subprocess.run([_which('pdftoppm'), '-png', '-scale-to-x', str(width),
                            '-scale-to-y', '-1', pdf_path, os.path.join(out_dir, 'page')],
                           check=True, capture_output=True)
            return sorted(glob.glob(os.path.join(out_dir, 'page*.png')))

        return ('pdftoppm', _poppler)

    if _which('mutool'):
        def _mutool(pdf_path, out_dir, width):
            subprocess.run([_which('mutool'), 'draw', '-o', os.path.join(out_dir, 'page-%03d.png'),
                            '-w', str(width), pdf_path], check=True, capture_output=True)
            return sorted(glob.glob(os.path.join(out_dir, 'page*.png')))

        return ('mutool', _mutool)

    try:
        from pdf2image import convert_from_path  # type: ignore

        def _pdf2image(pdf_path, out_dir, width):
            images = convert_from_path(pdf_path)
            paths = []
            for index, image in enumerate(images):
                path = os.path.join(out_dir, f'page-{index + 1:02d}.png')
                image.save(path)
                paths.append(path)
            return paths

        return ('pdf2image', _pdf2image)
    except Exception:
        pass

    return (None, None)


def available_renderers() -> dict:
    soffice = _soffice()
    name, _ = _pdf_rasteriser() if soffice else (None, None)
    return {
        'powerpoint': powerpoint_available(),
        'libreoffice': soffice is not None,
        'libreofficePath': soffice,
        'pdfRasteriser': name,
        'ready': powerpoint_available() or (soffice is not None and name is not None),
    }


# ------------------------------------------------------------- renderers ---

_PPT_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$src = __SRC__
$out = __OUT__
New-Item -ItemType Directory -Force -Path $out | Out-Null
$app = New-Object -ComObject PowerPoint.Application
try {
  $pres = $app.Presentations.Open($src, $true, $false, $false)
  try {
    $count = $pres.Slides.Count
    for ($i = 1; $i -le $count; $i++) {
      $file = Join-Path $out ("page-{0:D2}.png" -f $i)
      $pres.Slides.Item($i).Export($file, "PNG", __W__, __H__)
    }
    Write-Output ("RENDERED " + $count)
  } finally { $pres.Close() }
} finally { $app.Quit() }
'''


def _render_powerpoint(pptx: str, out_dir: str, width: int, height: int) -> list[str]:
    shell = _powershell()
    if not shell:
        raise RenderUnavailable('PowerShell not found for the PowerPoint renderer')
    script = (_PPT_SCRIPT
              .replace('__SRC__', _ps_quote(pptx))
              .replace('__OUT__', _ps_quote(out_dir))
              .replace('__W__', str(width))
              .replace('__H__', str(height)))
    script_path = os.path.join(out_dir, '_export.ps1')
    # `utf-8-sig` writes a BOM, and Windows PowerShell 5.1 honours it; without the
    # BOM the file is decoded as the system ANSI code page and a deck path
    # containing Chinese arrives as `D:\agent椤圭洰\...`, so PowerPoint is asked to
    # open a file that does not exist. The failure is reported as "PowerPoint
    # could not open the file", which points at the deck rather than the script,
    # and `render()` then falls back to LibreOffice — so the whole pipeline looks
    # healthy while never once running through PowerPoint. Keep the BOM.
    with open(script_path, 'w', encoding='utf-8-sig') as handle:
        handle.write(script)
    proc = subprocess.run([shell, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', script_path],
                          capture_output=True, text=True, timeout=600)
    pages = sorted(glob.glob(os.path.join(out_dir, 'page-*.png')))
    if not pages:
        raise RenderUnavailable(
            'PowerPoint export produced no pages: '
            + (proc.stderr or proc.stdout or '').strip()[:400])
    return pages


def _ps_quote(path: str) -> str:
    return "'" + os.path.abspath(path).replace("'", "''") + "'"


def _render_libreoffice(pptx: str, out_dir: str, width: int) -> list[str]:
    soffice = _soffice()
    if not soffice:
        raise RenderUnavailable('LibreOffice not found')
    name, rasterise = _pdf_rasteriser()
    if rasterise is None:
        raise RenderUnavailable(
            'LibreOffice found but no PDF rasteriser; install pypdfium2 or poppler (pdftoppm)')
    profile = os.path.join(tempfile.gettempdir(), 'pptc-lo-profile')
    pdf_dir = os.path.join(out_dir, '_pdf')
    os.makedirs(pdf_dir, exist_ok=True)
    proc = subprocess.run(
        [soffice, '--headless', '--norestore', f'-env:UserInstallation=file:///{profile.replace(os.sep, "/").lstrip("/")}',
         '--convert-to', 'pdf', '--outdir', pdf_dir, pptx],
        capture_output=True, text=True, timeout=600)
    pdfs = glob.glob(os.path.join(pdf_dir, '*.pdf'))
    if not pdfs:
        raise RenderUnavailable('LibreOffice produced no PDF: '
                                + (proc.stderr or proc.stdout or '').strip()[:400])
    pages = rasterise(pdfs[0], out_dir, width)
    if not pages:
        raise RenderUnavailable('PDF rasteriser produced no pages')
    return pages


# ---------------------------------------------------------------- sheets ---

def _thumbnails(pages: list[str], out_dir: str, width: int = 360) -> list[str]:
    paths = []
    for index, page in enumerate(pages):
        try:
            with Image.open(page) as image:
                ratio = width / image.width
                thumb = image.resize((width, max(1, int(image.height * ratio))), Image.LANCZOS)
                path = os.path.join(out_dir, f'thumb-{index + 1:02d}.png')
                thumb.save(path)
                paths.append(path)
        except Exception:
            continue
    return paths


def contact_sheet(pages: list[str], out_path: str, columns: int = 3,
                  cell_w: int = 420, gap: int = 18, label: bool = True) -> str:
    if not pages:
        return ''
    with Image.open(pages[0]) as first:
        aspect = first.height / max(1, first.width)
    cell_h = int(cell_w * aspect)
    rows = (len(pages) + columns - 1) // columns
    pad = gap
    sheet_w = columns * cell_w + (columns + 1) * pad
    sheet_h = rows * cell_h + (rows + 1) * pad
    sheet = Image.new('RGB', (sheet_w, sheet_h), (16, 16, 18))
    for index, page in enumerate(pages):
        row, col = divmod(index, columns)
        x = pad + col * (cell_w + pad)
        y = pad + row * (cell_h + pad)
        try:
            with Image.open(page) as image:
                sheet.paste(image.convert('RGB').resize((cell_w, cell_h), Image.LANCZOS), (x, y))
        except Exception:
            continue
    sheet.save(out_path)
    return out_path


# ------------------------------------------------------------------ main ---

def render(pptx: str, out_dir: str | None = None, *, width: int = DEFAULT_WIDTH,
           height: int | None = None, renderer: str = 'auto',
           contact: bool = True) -> RenderResult:
    """Render every page of ``pptx`` to PNG and return the artifact paths."""
    if not os.path.exists(pptx):
        raise FileNotFoundError(f'presentation not found: {pptx}')
    height = height or int(round(width * 9 / 16))
    out_dir = out_dir or os.path.join(os.path.dirname(os.path.abspath(pptx)), 'render')
    pages_dir = os.path.join(out_dir, 'pages')
    os.makedirs(pages_dir, exist_ok=True)
    for stale in glob.glob(os.path.join(pages_dir, '*.png')):
        os.remove(stale)

    started = time.time()
    notes: list[str] = []
    chosen = renderer.lower()
    result_pages: list[str] = []

    if chosen in ('auto', 'powerpoint'):
        if powerpoint_available():
            try:
                result_pages = _render_powerpoint(pptx, pages_dir, width, height)
                chosen = 'powerpoint'
            except Exception as error:
                if renderer == 'powerpoint':
                    raise
                notes.append(f'PowerPoint failed, falling back: {error}')
                chosen = 'fallback'
        else:
            chosen = 'fallback'
        if chosen == 'fallback':
            if not _soffice():
                raise RenderUnavailable(
                    'No renderer available. Install Microsoft PowerPoint, or LibreOffice '
                    'plus pypdfium2 (`pip install pypdfium2`) or poppler, then retry.')

    if chosen in ('libreoffice', 'fallback', 'auto'):
        result_pages = _render_libreoffice(pptx, pages_dir, width)
        chosen = 'libreoffice'

    thumbs = _thumbnails(result_pages, out_dir)
    sheet = ''
    if contact:
        sheet = contact_sheet(result_pages, os.path.join(out_dir, 'contact-sheet.png'))

    result = RenderResult(
        renderer=chosen,
        pages=result_pages,
        thumbnails=thumbs,
        contact_sheet=sheet,
        width=width,
        height=height,
        elapsed=time.time() - started,
        notes=notes,
    )
    with open(os.path.join(out_dir, 'render.json'), 'w', encoding='utf-8') as handle:
        json.dump(result.as_dict(), handle, ensure_ascii=False, indent=2)
    return result
