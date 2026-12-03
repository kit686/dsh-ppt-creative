"""font_table.py — 按真文件建字体表（引擎内唯一的字体解析器）

**来源**：`v2/fonts.py` 原样搬进引擎（P2）。原来它靠 `sys.path` 塞 `v2/` 才能被
`measure.py` 找到，于是「哑渲染器」反向依赖开发目录、拷走 engine 就解析不到字体。
现在这是引擎自己的模块，`engine/` 单独拷到任何目录都能量宽。


为什么要有它：老引擎 `engine/pptc/measure.py` 维护了一张手写的「家族名 → 文件名」映射表，
其中两条直接把 Noto Sans SC / Source Han Sans SC 指到 `msyh.ttc`（微软雅黑）上，
于是「Noto 的字宽」其实一直是雅黑的字宽，静默错误。另有 'HarmonyOS Sans SC Regular'
指向本机并不存在的文件。**表是记忆，不是测量。**

本模块改为一件事：**打开每个字体文件，读它自己的 name 表。**
家族名（英文名 + 本地语言名双份）、字重、斜体、轮廓类型、字形数，全部来自文件本身。

扫描目录（顺序即优先级）：
    %LOCALAPPDATA%\\Microsoft\\Windows\\Fonts   用户级安装（PowerPoint 实际用的）
    %SystemRoot%\\Fonts                          系统级
    <包根>/fonts/**                              插件随包自带（发布形态）
    engine/fonts                                 更早的遗留位置
    /usr/share/fonts, /Library/Fonts             *nix

    `DSH_PPT_FONT_DIR` 可用 `;` 分隔的绝对路径插到最前面；`DSH_PPT_FONT_INDEX`
    指定索引缓存文件（默认跟着第一个自带字体目录走）。

用法（模块化后仍可当脚本跑）：
    python -m pptc.font_table --build          重建索引（默认自动缓存）
    python -m pptc.font_table --list 思源      按关键字查族
    python -m pptc.font_table --resolve "Noto Serif SC" --bold
    python -m pptc.font_table --check <一份 deck.json>   体检那份 deck 用到的字体
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent          # engine/pptc
ROOT = HERE.parents[1]                          # 仓库根 / 插件根


def _extra_dirs() -> list[Path]:
    raw = os.environ.get("DSH_PPT_FONT_DIR") or ""
    return [Path(p) for p in raw.split(";") if p.strip()]


# `fonts/` beside the package is the only bundled location. There used to be a second
# probe at `<root>/v2/fonts`, from when the development tree kept 133 MB of typefaces
# one level down; `v2/` left the workspace on 2026-12-03 and the probe with it.
BUNDLED_DIRS = [p for p in (ROOT / "fonts",) if p.is_dir()]
BUNDLED = BUNDLED_DIRS[0] if BUNDLED_DIRS else ROOT / "fonts"
CACHE = Path(os.environ.get("DSH_PPT_FONT_INDEX") or (BUNDLED / "index.json"))
EXTS = {".ttf", ".otf", ".ttc", ".otc"}
ENGLISH = 0x409


def scan_dirs() -> list[Path]:
    dirs: list[Path] = list(_extra_dirs())
    local = os.environ.get("LOCALAPPDATA")
    if local:
        dirs.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
    dirs.append(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts")
    dirs += BUNDLED_DIRS
    dirs.append(ROOT / "engine" / "fonts")
    dirs += [Path("/usr/share/fonts"), Path("/Library/Fonts")]
    return [d for d in dirs if d.is_dir()]


# ------------------------------------------------------------------ 读文件 ---

def _names(tt) -> dict[int, dict[int, str]]:
    """{nameID: {langID: text}}，只取 Windows Unicode 平台。"""
    out: dict[int, dict[int, str]] = {}
    for rec in tt["name"].names:
        if rec.platformID != 3:
            continue
        try:
            text = rec.toUnicode()
        except Exception:
            continue
        if not text.strip():
            continue
        out.setdefault(rec.nameID, {})[rec.langID] = text
    return out


def _pick(names: dict[int, dict[int, str]], ids: tuple[int, ...]) -> tuple[str | None, str | None]:
    """返回 (英文名, 本地名)。英文优先 0x409，本地取同一条目的任意语言。"""
    en = local = None
    for nid in ids:
        row = names.get(nid)
        if not row:
            continue
        if en is None and ENGLISH in row:
            en = row[ENGLISH]
        if local is None:
            local = next(iter(row.values()))
        if en:
            break
    return en, local


def read_face(path: Path, index: int = 0) -> dict | None:
    from fontTools.ttLib import TTFont
    try:
        tt = TTFont(str(path), fontNumber=index, lazy=True)
    except Exception:
        return None
    try:
        names = _names(tt)
        fam_en, fam_local = _pick(names, (16, 1))
        sty_en, sty_local = _pick(names, (17, 2))
        ps = (names.get(6, {}).get(ENGLISH))
        os2 = tt["OS/2"] if "OS/2" in tt else None
        weight = int(os2.usWeightClass) if os2 else 400
        italic = bool(os2.fsSelection & 0x01) if os2 else False
        if not italic:
            mac = tt["head"].macStyle if "head" in tt else 0
            italic = bool(mac & 0x02)
        # 一个文件可能有多条 family 名（个别字体把 family 也放进 21/22 号）
        aliases = sorted({v for nid in (1, 16, 21) for v in (names.get(nid) or {}).values()})
        return {
            "path": str(path),
            "index": index,
            "family": fam_en or fam_local,
            "familyLocal": fam_local,
            "style": sty_en or sty_local or "Regular",
            "styleLocal": sty_local,
            "postscript": ps,
            "aliases": aliases,
            "weight": weight,
            "italic": italic,
            "outline": "CFF" if "CFF " in tt else "TrueType",
            "glyphs": tt["maxp"].numGlyphs,
        }
    except Exception:
        return None
    finally:
        try:
            tt.close()
        except Exception:
            pass


def read_file(path: Path) -> list[dict]:
    if path.suffix.lower() in (".ttc", ".otc"):
        try:
            from fontTools.ttLib import TTCollection
            coll = TTCollection(str(path), lazy=True)
            n = len(coll.fonts)
            coll.close()
        except Exception:
            n = 1
        faces = [read_face(path, i) for i in range(min(n, 24))]
        return [f for f in faces if f]
    one = read_face(path)
    return [one] if one else []


# -------------------------------------------------------------------- 索引 ---

def _fingerprint() -> list[list]:
    fp = []
    for d in scan_dirs():
        for p in sorted(d.rglob("*")):
            if p.suffix.lower() in EXTS and p.is_file():
                try:
                    st = p.stat()
                except OSError:
                    continue
                fp.append([str(p), int(st.st_mtime), st.st_size])
    return fp


def build(verbose: bool = False) -> dict:
    t0 = time.time()
    faces: list[dict] = []
    for d in scan_dirs():
        for p in sorted(d.rglob("*")):
            if p.suffix.lower() not in EXTS or not p.is_file():
                continue
            got = read_file(p)
            faces.extend(got)
            if verbose and got:
                print(f"  {p.name:<42} {len(got)} 面")
    idx = {
        "builtAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "scannedDirs": [str(d) for d in scan_dirs()],
        "fingerprint": _fingerprint(),
        "faces": faces,
    }
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(idx, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass  # 只读安装目录：这次的索引留在内存里，不影响本进程量宽
    if verbose:
        print(f"\n索引 {len(faces)} 面，用时 {time.time()-t0:.1f}s → {CACHE}")
    return idx


_INDEX: dict | None = None


def load(rebuild: bool = False) -> dict:
    """进程内只校验一次指纹。

    原来每次 `path_for()` 都要 rglob 一遍字体目录（系统字体 + 随包字体几百个文件），
    而一页 deck 有上百个文字层——量宽被文件系统 stat 拖成主要开销。指纹校验一次
    就够：字体在同一个进程生命周期里不会变。
    """
    global _INDEX
    if _INDEX is not None and not rebuild:
        return _INDEX
    if not rebuild and CACHE.exists():
        try:
            idx = json.loads(CACHE.read_text(encoding="utf-8"))
            if idx.get("fingerprint") == _fingerprint():
                _INDEX = idx
                return idx
        except Exception:
            pass
    _INDEX = build()
    return _INDEX


# ------------------------------------------------------------------ 解析 ---

def _norm(s: str) -> str:
    return "".join(ch for ch in (s or "").casefold() if not ch.isspace())


class Resolved(dict):
    @property
    def path(self):
        return self["path"]

    @property
    def exact(self):
        return self["exact"]

    def __str__(self):
        return (f"{self['family']} {self['style']} → {Path(self['path']).name} "
                f"[{self['outline']}, {self['glyphs']} 字形]{'' if self['exact'] else ' ⚠️非精确匹配'}")


def candidates(family: str, idx: dict | None = None) -> list[dict]:
    idx = idx or load()
    key = _norm(family)
    return [f for f in idx["faces"]
            if any(_norm(a) == key for a in (f.get("aliases") or []) + [f["family"], f["familyLocal"]])]


def resolve(family: str, bold: bool = False, italic: bool = False,
            idx: dict | None = None) -> Resolved | None:
    """按家族名找一个**真实存在**的面。找不到就返回 None——绝不回退到别的家族。
    回退到别的家族是本模块要根除的病：宁可让上游走估值，也不要静默用错字体。"""
    cands = candidates(family, idx)
    if not cands:
        return None
    if italic:
        it = [f for f in cands if f["italic"]]
        cands = it or cands

    def rank(f):
        w = f["weight"]
        # 粗体：近 700 最优；常规：近 400 最优
        target = 700 if bold else 400
        return (abs(w - target), 0 if f["outline"] == "TrueType" else 1)

    best = min(cands, key=rank)
    want = 700 if bold else 400
    exact = (best["weight"] >= 600) if bold else (best["weight"] < 600 and not best["italic"])
    return Resolved(best, exact=exact)


def path_for(family: str, bold: bool = False, italic: bool = False) -> str | None:
    r = resolve(family, bold, italic)
    return r["path"] if r else None


def families() -> list[str]:
    idx = load()
    return sorted({f["family"] for f in idx["faces"] if f["family"]})


# ------------------------------------------------------------------- 体检 ---

def check_deck(deck_path: Path) -> int:
    deck = json.loads(Path(deck_path).read_text(encoding="utf-8"))
    idx = load()
    declared: dict[str, list[str]] = {}

    def note(fam: str, where: str):
        declared.setdefault(fam, [])
        if where not in declared[fam]:
            declared[fam].append(where)

    dna = (deck.get("deck") or {}).get("dna") or {}
    for role, fam in (dna.get("fonts") or {}).items():
        if fam:
            note(fam, f"dna.{role}")
    for i, slide in enumerate(deck.get("slides") or [], 1):
        for layer in slide.get("layers") or []:
            fam = layer.get("font")
            if fam:
                note(fam, f"slide{i}:{layer.get('name')}")

    print(f"== 字体体检 {Path(deck_path).name} · 索引 {len(idx['faces'])} 面 ==")
    bad = 0
    for fam in sorted(declared):
        r = resolve(fam, idx=idx)
        used = declared[fam]
        where = used[0] + (f" 等 {len(used)} 处" if len(used) > 1 else "")
        if r is None:
            bad += 1
            print(f"  ❌ {fam:<26} 本机无此家族 → PowerPoint 会静默回退，字宽不可信   ({where})")
        elif not r.exact and r["weight"] >= 600:
            print(f"  ⚠️  {fam:<26} {r}   （常规字重缺失，量宽偏宽=安全方向）   ({where})")
        else:
            print(f"  ✅ {fam:<26} {r}   ({where})")
    print()
    if bad:
        print(f"  {bad} 个家族解析不到。字体不在 npm 包里：装到系统字体目录，"
              f"或把字体文件放进包旁边的 fonts/。装法见 README「Install」")
        return 1
    print("  全部家族可解析到真实文件。")
    return 0


def main() -> int:
    args = sys.argv[1:]
    if "--build" in args:
        build(verbose=True)
        return 0
    if "--list" in args:
        q = None
        if "--list" in args and args.index("--list") + 1 < len(args):
            nxt = args[args.index("--list") + 1]
            q = nxt if not nxt.startswith("--") else None
        idx = load()
        rows = idx["faces"]
        if q:
            rows = [f for f in rows if _norm(q) in _norm(f["family"]) or _norm(q) in _norm(f["familyLocal"])]
        seen = set()
        for f in sorted(rows, key=lambda x: (x["family"] or "", x["weight"])):
            k = (f["family"], f["style"], f["weight"])
            if k in seen:
                continue
            seen.add(k)
            print(f"  {f['family']:<30} {f['style']:<12} w{f['weight']:<4} "
                  f"{'I' if f['italic'] else ' '} {f['outline']:<8} {f['glyphs']:>6}  {Path(f['path']).name}")
        print(f"\n  {len(seen)} 项")
        return 0
    if "--resolve" in args:
        i = args.index("--resolve")
        fam = args[i + 1] if i + 1 < len(args) else ""
        r = resolve(fam, bold="--bold" in args, italic="--italic" in args)
        print(r if r else f"❌ 解析不到：{fam}")
        return 0 if r else 1
    if "--check" in args:
        i = args.index("--check")
        return check_deck(Path(args[i + 1])) if i + 1 < len(args) else 2
    print(__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
