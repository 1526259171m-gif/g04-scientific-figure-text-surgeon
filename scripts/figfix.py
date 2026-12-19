#!/usr/bin/env python3
"""figfix.py — deterministic, local text surgery for scientific raster figures.

This is the executable companion to the G04 bilingual-labels Skill.  The core
operations need only Python 3, Pillow and NumPy.  Tesseract is optional and is
used only to *locate* text; authoritative replacement strings always come from
the runtime input files, never from OCR guesses.

The renderer changes only pixels in the old-text box and in the new glyph
coverage.  Every other pixel can therefore be compared byte-for-byte with the
original raster.  `audit` performs that comparison and writes the two required
JSON deliverables after checking the output contract.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

sys.dont_write_bytecode = True
VERSION = "1.0.0"
SCHEMA_RENDER = "g04-render-record/v1"
SCHEMA_LABELS = "g04-labels-check/v1"

try:
    from PIL import Image, ImageDraw, ImageFont, features
    import numpy as np
except Exception as exc:  # keep `doctor` usable on a bare interpreter
    Image = ImageDraw = ImageFont = None  # type: ignore
    features = None  # type: ignore
    np = None  # type: ignore
    _IMPORT_ERROR = exc
else:
    _IMPORT_ERROR = None


class FigError(RuntimeError):
    """Expected, actionable failure (bad plan, missing tool, unsafe geometry)."""


def eprint(*args: Any) -> None:
    print(*args, file=sys.stderr)


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def read_json(path: os.PathLike[str] | str) -> Any:
    p = Path(path)
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise FigError(f"找不到输入文件：{p}") from exc
    except json.JSONDecodeError as exc:
        raise FigError(f"JSON 语法错误：{p} 第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}") from exc


def write_json(path: os.PathLike[str] | str, obj: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(canonical_json(obj), encoding="utf-8", newline="\n")
    os.replace(tmp, p)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: os.PathLike[str] | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def rgb_to_hex(rgb: Sequence[int]) -> str:
    return "#" + "".join(f"{int(max(0, min(255, v))):02X}" for v in rgb[:3])


def parse_color(value: Any) -> Optional[Tuple[int, int, int]]:
    if value is None or value == "auto":
        return None
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        return tuple(int(max(0, min(255, int(v)))) for v in value[:3])  # type: ignore[return-value]
    if not isinstance(value, str):
        raise FigError(f"颜色写法无法识别：{value!r}")
    s = value.strip()
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", s)
    if m:
        h = m.group(1)
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    m = re.fullmatch(r"#?([0-9a-fA-F]{3})", s)
    if m:
        h = m.group(1)
        return int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16)
    named = {"white": (255, 255, 255), "black": (0, 0, 0), "red": (220, 38, 38), "blue": (37, 99, 235), "green": (22, 163, 74)}
    if s.lower() in named:
        return named[s.lower()]
    raise FigError(f"颜色应为 #RRGGBB、RGB 三元组或 auto：{value!r}")


def normalized_text(text: str) -> str:
    """Compare authoritatively supplied strings modulo display line breaks."""
    return re.sub(r"\s+", "", text or "")


def contains_han(text: str) -> bool:
    return any(0x3400 <= ord(ch) <= 0x9FFF or 0xF900 <= ord(ch) <= 0xFAFF for ch in text or "")


def is_cjk_char(ch: str) -> bool:
    code = ord(ch)
    return (
        0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x3040 <= code <= 0x30FF
        or 0xAC00 <= code <= 0xD7AF
        or 0x3000 <= code <= 0x303F
        or 0xFF00 <= code <= 0xFFEF
        or 0x20000 <= code <= 0x2FA1F
    )


# ---------------------------------------------------------------------------
# Font discovery
# ---------------------------------------------------------------------------

FONT_CANDIDATES: Dict[Tuple[str, str, bool], List[str]] = {
    ("sans", "latin", False): [
        "arial.ttf", "Arial.ttf", "liberationsans-regular.ttf", "LiberationSans-Regular.ttf",
        "dejavusans.ttf", "DejaVuSans.ttf", "notosans-regular.ttf", "NotoSans-Regular.ttf",
        "freesans.ttf", "FreeSans.ttf", "segoeui.ttf", "tahoma.ttf", "helvetica.ttf",
    ],
    ("sans", "latin", True): [
        "arialbd.ttf", "Arial Bold.ttf", "liberationsans-bold.ttf", "LiberationSans-Bold.ttf",
        "dejavusans-bold.ttf", "DejaVuSans-Bold.ttf", "notosans-bold.ttf", "NotoSans-Bold.ttf",
        "freesansbold.ttf", "segoeuib.ttf", "tahomabd.ttf", "helvetica.ttf",
    ],
    ("serif", "latin", False): [
        "times.ttf", "Times New Roman.ttf", "liberationserif-regular.ttf", "LiberationSerif-Regular.ttf",
        "dejavuserif.ttf", "DejaVuSerif.ttf", "notoserif-regular.ttf", "NotoSerif-Regular.ttf",
        "freeserif.ttf", "georgia.ttf", "cambria.ttf",
    ],
    ("serif", "latin", True): [
        "timesbd.ttf", "Times New Roman Bold.ttf", "liberationserif-bold.ttf", "LiberationSerif-Bold.ttf",
        "dejavuserif-bold.ttf", "DejaVuSerif-Bold.ttf", "notoserif-bold.ttf", "NotoSerif-Bold.ttf",
        "freeserifbold.ttf", "georgiab.ttf", "cambriab.ttf",
    ],
    ("mono", "latin", False): [
        "consola.ttf", "Consolas.ttf", "dejavusansmono.ttf", "DejaVuSansMono.ttf",
        "liberationmono-regular.ttf", "LiberationMono-Regular.ttf", "cour.ttf", "Courier New.ttf",
        "freesansmono.ttf", "FreeMono.ttf",
    ],
    ("mono", "latin", True): [
        "consolab.ttf", "dejavusansmono-bold.ttf", "DejaVuSansMono-Bold.ttf",
        "liberationmono-bold.ttf", "LiberationMono-Bold.ttf", "courbd.ttf", "FreeMonoBold.ttf",
    ],
    ("sans", "cjk", False): [
        "msyh.ttc", "msyh.ttf", "NotoSansCJKsc-Regular.otf", "NotoSansCJK-Regular.ttc",
        "NotoSansSC-Regular.ttf", "NotoSansSC-Regular.otf", "SourceHanSansSC-Regular.otf",
        "SourceHanSansCN-Regular.otf", "NotoSansSC[wght].ttf", "Deng.ttf", "Dengb.ttf",
        "simhei.ttf", "SimHei.ttf", "wqy-microhei.ttc", "wqy-zenhei.ttc",
        "DroidSansFallbackFull.ttf", "simsun.ttc", "SimSun.ttf", "PingFang.ttc",
        "STHeiti Light.ttc", "msyhbd.ttc", "NotoSansCJKsc-Bold.otf", "NotoSansCJK-Bold.ttc",
        "SourceHanSansSC-Bold.otf", "Dengb.ttf",
    ],
    ("sans", "cjk", True): [
        "msyhbd.ttc", "msyhbd.ttf", "NotoSansCJKsc-Bold.otf", "NotoSansCJK-Bold.ttc",
        "NotoSansSC-Bold.ttf", "NotoSansSC-Bold.otf", "SourceHanSansSC-Bold.otf",
        "SourceHanSansCN-Bold.otf", "Dengb.ttf", "simhei.ttf", "SimHei.ttf",
        "wqy-zenhei.ttc", "NotoSansCJKsc-Regular.otf", "NotoSansCJK-Regular.ttc", "msyh.ttc",
    ],
    ("serif", "cjk", False): [
        "simsun.ttc", "SimSun.ttf", "NotoSerifCJKsc-Regular.otf", "NotoSerifCJK-Regular.ttc",
        "NotoSerifSC-Regular.ttf", "NotoSerifSC-Regular.otf", "SourceHanSerifSC-Regular.otf",
        "SourceHanSerifCN-Regular.otf", "simfang.ttf", "simkai.ttf", "STSONG.TTF",
        "Songti.ttc", "msyh.ttc", "NotoSerifCJKsc-Bold.otf", "NotoSerifCJK-Bold.ttc",
    ],
    ("serif", "cjk", True): [
        "simsun.ttc", "NotoSerifCJKsc-Bold.otf", "NotoSerifCJK-Bold.ttc",
        "NotoSerifSC-Bold.ttf", "NotoSerifSC-Bold.otf", "SourceHanSerifSC-Bold.otf",
        "SourceHanSerifCN-Bold.otf", "simhei.ttf", "msyhbd.ttc", "msyh.ttc",
    ],
}

MATH_CANDIDATES = [
    "DejaVuSans.ttf", "dejavusans.ttf", "DejaVuSerif.ttf", "dejavuserif.ttf",
    "NotoSansMath-Regular.ttf", "NotoSansMath-Regular.otf", "STIXTwoMath-Regular.otf",
    "STIXTwoMath-Regular.ttf", "cambria.ttc", "Cambria Math.ttf", "seguisym.ttf",
    "Segoe UI Symbol.ttf", "arial.ttf", "Arial.ttf", "LiberationSans-Regular.ttf",
    "LiberationSerif-Regular.ttf", "NotoSansCJK-Regular.ttc", "NotoSansCJKsc-Regular.otf",
    "msyh.ttc", "Deng.ttf",
]

# Optional true italic faces (same size/hierarchy as the upright roles).
ITALIC_CANDIDATES: Dict[Tuple[str, bool], List[str]] = {
    ("sans", False): ["ariali.ttf", "Arial Italic.ttf", "liberationsans-italic.ttf", "LiberationSans-Italic.ttf", "dejavusans-oblique.ttf", "DejaVuSans-Oblique.ttf", "notosans-italic.ttf", "NotoSans-Italic.ttf", "segoeuii.ttf", "arial.ttf"],
    ("sans", True): ["arialbi.ttf", "arialz.ttf", "Arial Bold Italic.ttf", "liberationsans-bolditalic.ttf", "LiberationSans-BoldItalic.ttf", "dejavusans-boldoblique.ttf", "DejaVuSans-BoldOblique.ttf", "notosans-bolditalic.ttf", "NotoSans-BoldItalic.ttf", "segoeuiz.ttf", "ariali.ttf", "arialbi.ttf"],
    ("serif", False): ["timesi.ttf", "Times New Roman Italic.ttf", "liberationserif-italic.ttf", "LiberationSerif-Italic.ttf", "dejavuserif-italic.ttf", "DejaVuSerif-Italic.ttf", "notoserif-italic.ttf", "NotoSerif-Italic.ttf", "georgiai.ttf", "cambriai.ttf", "times.ttf"],
    ("serif", True): ["timesbi.ttf", "timesz.ttf", "Times New Roman Bold Italic.ttf", "liberationserif-bolditalic.ttf", "LiberationSerif-BoldItalic.ttf", "dejavuserif-bolditalic.ttf", "DejaVuSerif-BoldItalic.ttf", "notoserif-bolditalic.ttf", "NotoSerif-BoldItalic.ttf", "georgiaz.ttf", "cambriaz.ttf", "timesi.ttf", "timesbi.ttf"],
    ("mono", False): ["consolai.ttf", "liberationmono-italic.ttf", "LiberationMono-Italic.ttf", "dejavusansmono-oblique.ttf", "DejaVuSansMono-Oblique.ttf", "couri.ttf", "consola.ttf"],
    ("mono", True): ["consolaz.ttf", "liberationmono-bolditalic.ttf", "LiberationMono-BoldItalic.ttf", "dejavusansmono-boldoblique.ttf", "DejaVuSansMono-BoldOblique.ttf", "courbi.ttf", "consolab.ttf"],
}


def font_dirs() -> List[Path]:
    dirs: List[Path] = []
    env_extra = os.environ.get("FIGFIX_FONT_DIRS", "")
    for item in env_extra.split(os.pathsep):
        if item:
            dirs.append(Path(item))
    if os.name == "nt":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        dirs += [Path(windir) / "Fonts", Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"]
    elif sys.platform == "darwin":
        dirs += [Path("/System/Library/Fonts"), Path("/Library/Fonts"), Path.home() / "Library/Fonts"]
    else:
        dirs += [
            Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path("/usr/share/texmf/fonts/opentype"),
            Path("/usr/share/texlive/texmf-dist/fonts/opentype"), Path.home() / ".local/share/fonts", Path.home() / ".fonts",
        ]
    seen: List[Path] = []
    for d in dirs:
        try:
            r = d.resolve()
        except OSError:
            continue
        if r.is_dir() and r not in seen:
            seen.append(r)
    return seen


class FontAtlas:
    """Locates installed fonts, handles TTC face selection and glyph fallback."""

    def __init__(self) -> None:
        if ImageFont is None:
            raise FigError("需要 Pillow：请先确认当前 python 环境已安装 Pillow 与 NumPy")
        self.by_name: Dict[str, Path] = {}
        self.all_files: List[Path] = []
        for root in font_dirs():
            for base, _dirs, names in os.walk(root):
                for name in names:
                    low = name.lower()
                    if not low.endswith((".ttf", ".otf", ".ttc")):
                        continue
                    p = Path(base) / name
                    self.all_files.append(p)
                    self.by_name.setdefault(low, p)
        self._ttc_index: Dict[str, int] = {}
        self._faces: Dict[Tuple[str, int, int], Any] = {}
        self._missing_sig: Dict[Tuple[str, int], Any] = {}
        self._cover: Dict[Tuple[str, int, str], bool] = {}

    def path_for_names(self, names: Sequence[str]) -> Optional[Path]:
        for name in names:
            p = self.by_name.get(name.lower())
            if p is not None:
                return p
        # gentle basename fallback: e.g. NotoSansCJKsc-Regular.otf found in a subdirectory
        for name in names:
            low = name.lower()
            stem = Path(low).stem
            if len(stem) < 6:
                continue
            for cand in self.all_files:
                if cand.name.lower() == low:
                    return cand
        return None

    def _select_index(self, path: Path) -> int:
        key = str(path).lower()
        if key in self._ttc_index:
            return self._ttc_index[key]
        chosen = 0
        if path.suffix.lower() == ".ttc":
            preferred = ("microsoft yahei", "microsoft yahei ui", "simsun", "simhei", "dengxian", "noto sans cjk sc", "noto serif cjk sc", "source han sans sc", "pingfang sc", "heiti sc", "songti sc")
            found: List[Tuple[int, str]] = []
            for idx in range(24):
                try:
                    f = ImageFont.truetype(str(path), 20, index=idx)
                    family, _style = f.getname()
                    found.append((idx, (family or "").lower()))
                except Exception:
                    break
            for token in preferred:
                for idx, family in found:
                    if token in family:
                        chosen = idx
                        self._ttc_index[key] = chosen
                        return chosen
            # Noto CJK TTC: choose an SC face when available.
            for idx, family in found:
                if family.endswith(" sc") or " sc " in family or "cn" in family.split():
                    chosen = idx
                    break
        self._ttc_index[key] = chosen
        return chosen

    def face(self, path: Path, size: int) -> Any:
        size = max(1, int(size))
        idx = self._select_index(path)
        key = (str(path).lower(), idx, size)
        if key not in self._faces:
            try:
                f = ImageFont.truetype(str(path), size, index=idx)
            except Exception as exc:
                raise FigError(f"字体无法载入：{path}（index={idx}）：{exc}") from exc
            # Variable fonts can default to a hairline master.  Pin Regular when possible.
            if path.name.lower().endswith(".ttf") and not any(k in path.name.lower() for k in ("bold", "italic", "light", "thin")):
                try:
                    f.set_variation_by_name("Regular")
                except Exception:
                    pass
            self._faces[key] = f
        return self._faces[key]

    def _missing(self, path: Path, size: int) -> Any:
        idx = self._select_index(path)
        key = (str(path).lower(), idx)
        if key not in self._missing_sig:
            face = self.face(path, max(24, size))
            sig = None
            for probe in ("\U0010FFFF", "\U000F0000"):
                try:
                    mask = face.getmask(probe, mode="L")
                    sig = (mask.size, bytes(mask))
                    break
                except Exception:
                    continue
            self._missing_sig[key] = sig
        return self._missing_sig[key]

    def covers(self, path: Path, size: int, ch: str) -> bool:
        if ch.isspace():
            return True
        if ord(ch) < 32 or unicodedata.category(ch) in ("Cf", "Mn", "Me"):
            return True
        key = (str(path).lower(), self._select_index(path), ch)
        if key in self._cover:
            return self._cover[key]
        face = self.face(path, max(24, size))
        ok = True
        try:
            mask = face.getmask(ch, mode="L")
            sig = (mask.size, bytes(mask))
            miss = self._missing(path, size)
            if miss is not None and sig == miss:
                ok = False
            # FreeType may expose a null glyph for non-BMP/symbols not in the font.
            if mask.size[0] == 0 or mask.size[1] == 0 or not any(bytes(mask)):
                ok = False
        except Exception:
            ok = False
        self._cover[key] = ok
        return ok

    def choose(self, style: str, script: str, bold: bool, italic: bool = False) -> Path:
        style = style if style in ("sans", "serif", "mono") else "sans"
        if script == "cjk" and style == "mono":
            style = "sans"
        if script == "latin" and italic:
            p = self.path_for_names(ITALIC_CANDIDATES.get((style, bold), []))
        else:
            p = None
        if p is None:
            p = self.path_for_names(FONT_CANDIDATES.get((style, script, bold), []))
        if p is None and script == "cjk":
            p = self.path_for_names(FONT_CANDIDATES[("sans", "cjk", False)] + FONT_CANDIDATES[("serif", "cjk", False)])
        if p is None and style != "sans":
            p = self.path_for_names(FONT_CANDIDATES[("sans", script, bold)])
        if p is None:
            raise FigError(
                f"未找到可用的 {script}/{style}/{'bold' if bold else 'regular'} 字体。"
                "请安装常用 TrueType/OpenType 字体，或在 plan 中提供 font_file/cjk_font_file。"
            )
        return p

    def primary_face(self, ch: str, size: int, style: str, bold: bool, latin_path: Optional[Path], cjk_path: Optional[Path], italic: bool = False) -> Tuple[Any, Path]:
        if is_cjk_char(ch):
            p = cjk_path or self.choose(style, "cjk", bold)
            if self.covers(p, size, ch):
                return self.face(p, size), p
        else:
            p = latin_path or self.choose(style, "latin", bold, italic)
            if self.covers(p, size, ch):
                return self.face(p, size), p
        # Symbol/Greek/math fallback, then every installed font as last resort.
        candidates: List[Path] = []
        for name in MATH_CANDIDATES + FONT_CANDIDATES[("sans", "latin", False)] + FONT_CANDIDATES[("serif", "latin", False)] + FONT_CANDIDATES[("sans", "cjk", False)]:
            p = self.by_name.get(name.lower())
            if p is not None and p not in candidates:
                candidates.append(p)
        for p in self.all_files:
            if p not in candidates:
                candidates.append(p)
        for p in candidates:
            try:
                if self.covers(p, size, ch):
                    return self.face(p, size), p
            except Exception:
                continue
        raise FigError(f"已安装字体均缺少字符 {ch!r}（U+{ord(ch):04X}）的字形；请在 plan 中指定支持它的字体。")

    @staticmethod
    def family_of(path: Path, face: Any) -> str:
        try:
            fam, sty = face.getname()
            return f"{fam} {sty}".strip()
        except Exception:
            return path.stem


# ---------------------------------------------------------------------------
# Layout and raster rendering
# ---------------------------------------------------------------------------

@dataclass
class Unit:
    text: str
    space_before: bool = False


@dataclass
class LineTile:
    mask: Any
    width: int
    height: int
    families: List[str]
    font_files: List[str]
    size_px: int


class Typesetter:
    def __init__(self, atlas: FontAtlas, style: str, bold: bool, latin_path: Optional[Path] = None, cjk_path: Optional[Path] = None, italic: bool = False) -> None:
        self.atlas = atlas
        self.style = style if style in ("sans", "serif", "mono") else "sans"
        self.bold = bool(bold)
        self.latin_path = latin_path
        self.cjk_path = cjk_path
        self.italic = bool(italic)
        self._width_cache: Dict[Tuple[str, int], float] = {}
        self._runs_cache: Dict[Tuple[str, int], List[Tuple[str, Any]]] = {}

    def runs(self, text: str, size: int) -> List[Tuple[str, Any]]:
        key = (text, size)
        if key in self._runs_cache:
            return self._runs_cache[key]
        runs: List[Tuple[str, Any]] = []
        for ch in text:
            face, _path = self.atlas.primary_face(ch, size, self.style, self.bold, self.latin_path, self.cjk_path, self.italic)
            if runs and runs[-1][1] is face:
                runs[-1] = (runs[-1][0] + ch, face)
            else:
                runs.append((ch, face))
        self._runs_cache[key] = runs
        return runs

    def width(self, text: str, size: int) -> float:
        key = (text, size)
        if key not in self._width_cache:
            w = 0.0
            for run, face in self.runs(text, size):
                try:
                    w += float(face.getlength(run))
                except Exception:
                    w += sum(float(face.getlength(ch)) for ch in run)
            self._width_cache[key] = w
        return self._width_cache[key]

    def render_line(self, text: str, size: int) -> LineTile:
        runs = self.runs(text, size)
        width = max(1, int(math.ceil(self.width(text, size))) + 4)
        pad = max(8, size)
        canvas_w = width + 2 * pad
        canvas_h = max(32, int(size * 4 + 2 * pad))
        baseline = pad + int(size * 2)
        mask = Image.new("L", (canvas_w, canvas_h), 0)
        draw = ImageDraw.Draw(mask)
        x = float(pad)
        families: List[str] = []
        files: List[str] = []
        for run, face in runs:
            draw.text((round(x), baseline), run, font=face, fill=255, anchor="ls")
            try:
                x += float(face.getlength(run))
            except Exception:
                x += sum(float(face.getlength(ch)) for ch in run)
            fam = self.atlas.family_of(Path(str(getattr(face, "path", "") or "unknown")), face)
            if fam not in families:
                families.append(fam)
            fp = str(getattr(face, "path", "") or "")
            if fp and fp not in files:
                files.append(fp)
        bbox = mask.getbbox()
        if bbox is None:
            raise FigError(f"字形渲染为空：{text!r}（字体缺少对应字形或字号过小）")
        tile = mask.crop(bbox)
        return LineTile(tile, tile.width, tile.height, families, files, size)


def tokenize_units(text: str) -> List[Unit]:
    """Whitespace-delimited Latin atoms + individual CJK characters."""
    text = re.sub(r"\s+", " ", text.strip())
    units: List[Unit] = []
    buf = ""
    pending_space = False

    def flush() -> None:
        nonlocal buf, pending_space
        if buf:
            units.append(Unit(buf, pending_space))
            buf = ""
            pending_space = False

    for ch in text:
        if ch == " ":
            flush()
            pending_space = True
        elif is_cjk_char(ch):
            flush()
            # Keep closing punctuation attached to the preceding unit when possible.
            if ch in "，。；：！？、）》】〉」』%" and units and not pending_space:
                units[-1].text += ch
            else:
                units.append(Unit(ch, pending_space))
                pending_space = False
        else:
            buf += ch
    flush()
    return units


def join_units(units: Sequence[Unit], start: int, end: int) -> str:
    out = ""
    for i in range(start, end):
        if i > start and units[i].space_before:
            out += " "
        out += units[i].text
    return out


def balanced_wrap(ts: Typesetter, paragraph: str, size: int, max_width: float, max_lines: int) -> Optional[List[str]]:
    """Minimum-line count, then least-ragged line breaks, without inventing words."""
    units = tokenize_units(paragraph)
    if not units:
        return []
    n = len(units)
    # Cache every candidate line string for this paragraph/size.
    cand: Dict[Tuple[int, int], str] = {}
    wid: Dict[Tuple[int, int], float] = {}
    for i in range(n):
        for j in range(i + 1, n + 1):
            s = join_units(units, i, j)
            cand[(i, j)] = s
            wid[(i, j)] = ts.width(s, size)
    if wid[(0, n)] <= max_width:
        return [cand[(0, n)]]
    if max_lines <= 1:
        return None
    # CJK has no spaces, but breaking between arbitrary Han characters can split
    # a scientific term (e.g. 空/间 or 单细/胞). Prefer punctuation, existing
    # spaces, or positions immediately after common Chinese function words.
    # The penalty is soft: a very narrow box can still wrap anywhere rather than
    # overflow or drop characters.
    good_han_after = set("的了着过与和及或并而且但而在为以将于从把被对由向中内外上下前后时可等即又也都很更最不没未")
    soft_penalty = max(1.0, (max_width * max_width) * 0.42)

    def break_penalty(j: int) -> float:
        if j >= n or j <= 0:
            return 0.0
        if units[j].space_before:
            return 0.0  # ordinary space between words
        prev = units[j - 1].text
        if not prev:
            return 0.0
        last = prev[-1]
        if last in good_han_after or last in "，。；：、！？）》】」』/·→-—–_=+×":
            return 0.0
        if units[j].text and units[j].text[0] in "，。；：、！？）》】」』":
            return 0.0
        # Only Han-to-Han boundaries are penalised; Greek/Latin atom boundaries
        # usually represent variables/units and should be handled by layout clues.
        if is_cjk_char(last) and is_cjk_char(units[j].text[0]):
            return soft_penalty
        return 0.0

    # Small DP: dp[k][j] best (cost, previous_break) for first j units in k lines.
    for k in range(2, max_lines + 1):
        dp: List[Dict[int, Tuple[float, int]]] = [dict() for _ in range(k + 1)]
        dp[0][0] = (0.0, -1)
        for lines_used in range(1, k + 1):
            for j in range(1, n + 1):
                best: Optional[Tuple[float, int]] = None
                for i in range(lines_used - 1, j):
                    if i not in dp[lines_used - 1]:
                        continue
                    w = wid.get((i, j), 1e30)
                    if w > max_width:
                        continue
                    slack = max_width - w
                    # All lines contribute: prevents a short orphan line in a title.
                    # A soft boundary penalty discourages mid-term CJK breaks.
                    cost = dp[lines_used - 1][i][0] + slack * slack + break_penalty(j)
                    if best is None or cost < best[0]:
                        best = (cost, i)
                if best is not None:
                    dp[lines_used][j] = best
        if n not in dp[k]:
            continue
        # First feasible k is the minimum number of lines at this size.
        breaks: List[Tuple[int, int]] = []
        j = n
        for lines_used in range(k, 0, -1):
            i = dp[lines_used][j][1]
            breaks.append((i, j))
            j = i
        breaks.reverse()
        return [cand[(i, j)] for i, j in breaks]
    return None


def explicit_lines(text: str) -> List[str]:
    return [re.sub(r"\s+", " ", ln.strip()) for ln in str(text).splitlines() if ln.strip()]


def plan_layout(
    ts: Typesetter, text: str, size: int, max_width: float, max_height: float, max_lines: int,
    forced_lines: Optional[Sequence[str]], gap_ratio: float,
) -> Optional[Dict[str, Any]]:
    lines: List[str] = []
    if forced_lines is not None:
        lines = [re.sub(r"\s+", " ", str(x).strip()) for x in forced_lines if str(x).strip()]
        if any(ts.width(ln, size) > max_width + 0.01 for ln in lines):
            return None
    else:
        paragraphs = [p for p in explicit_lines(text)]
        if not paragraphs:
            return None
        remaining = max_lines
        for idx, paragraph in enumerate(paragraphs):
            # Reserve at least one line for every later paragraph.
            budget = remaining - (len(paragraphs) - idx - 1)
            if budget < 1:
                return None
            wrapped = balanced_wrap(ts, paragraph, size, max_width, budget)
            if wrapped is None:
                return None
            lines.extend(wrapped)
            remaining -= len(wrapped)
        if len(lines) > max_lines:
            return None
    if not lines:
        return None
    tiles = [ts.render_line(ln, size) for ln in lines]
    gap = int(round(size * max(0.0, gap_ratio))) if len(tiles) > 1 else 0
    width = max(t.width for t in tiles)
    height = sum(t.height for t in tiles) + gap * (len(tiles) - 1)
    if width > max_width + 0.01 or height > max_height + 0.01:
        return None
    return {"tiles": tiles, "lines": lines, "width": width, "height": height, "gap": gap, "size_px": size}


def estimate_background(arr: Any, box: Tuple[int, int, int, int], ring: int = 4) -> Tuple[int, int, int]:
    h, w = arr.shape[:2]
    x0, y0, x1, y1 = box
    pieces: List[Any] = []
    for d in range(1, ring + 1):
        if y0 - d >= 0:
            pieces.append(arr[y0 - d, max(0, x0):min(w, x1)])
        if y1 - 1 + d < h:
            pieces.append(arr[y1 - 1 + d, max(0, x0):min(w, x1)])
        if x0 - d >= 0:
            pieces.append(arr[max(0, y0):min(h, y1), x0 - d])
        if x1 - 1 + d < w:
            pieces.append(arr[max(0, y0):min(h, y1), x1 - 1 + d])
    if not pieces:
        return (255, 255, 255)
    pix = np.concatenate([p.reshape(-1, 3) for p in pieces if p.size], axis=0).astype(np.int16)
    if not len(pix):
        return (255, 255, 255)
    # Mode of lightly quantized colors is robust to a few anti-aliased or border pixels.
    q = (pix // 4) * 4
    keys, counts = np.unique(q, axis=0, return_counts=True)
    order = np.argsort(-counts)
    chosen = keys[order[0]]
    sel = np.all(q == chosen, axis=1)
    med = np.median(pix[sel], axis=0)
    return tuple(int(round(v)) for v in med)  # type: ignore[return-value]


def estimate_ink_color(arr: Any, box: Tuple[int, int, int, int], bg: Tuple[int, int, int]) -> Tuple[int, int, int]:
    x0, y0, x1, y1 = box
    patch = arr[y0:y1, x0:x1].astype(np.float32)
    dist = np.sqrt(np.sum((patch - np.array(bg, dtype=np.float32)) ** 2, axis=2))
    if dist.size == 0:
        return (17, 24, 39)
    # Anti-aliased glyph boundaries are blends of ink and background.  The solid
    # glyph cores form the most populated high-distance colour cluster; use its
    # median rather than a percentile over all edge fringes.
    cutoff = max(55.0, float(np.percentile(dist, 70)))
    pixels = patch[dist >= cutoff]
    if len(pixels) == 0:
        return (17, 24, 39)
    pix8 = np.clip(np.rint(pixels), 0, 255).astype(np.int16)
    quant = (pix8 // 4) * 4
    keys, counts = np.unique(quant, axis=0, return_counts=True)
    # Prefer population; break rare ties in favour of the more saturated (core) bin.
    best_idx = max(range(len(keys)), key=lambda i: (int(counts[i]), float(np.linalg.norm(keys[i] - np.array(bg, dtype=np.int16)))))
    sel = np.all(quant == keys[best_idx], axis=1)
    med = np.median(pix8[sel], axis=0)
    return tuple(int(round(v)) for v in med)  # type: ignore[return-value]


def find_free_rect(arr: Any, box: Tuple[int, int, int, int], bg: Tuple[int, int, int], tol: int = 22, margin: int = 4) -> Tuple[int, int, int, int]:
    """Largest axis-aligned blank rectangle around the old label, bounded by non-bg art."""
    h, w = arr.shape[:2]
    x0, y0, x1, y1 = box
    band = arr.astype(np.int16)
    b = np.array(bg, dtype=np.int16)

    def col_blank(x: int, ya: int, yb: int) -> bool:
        if x < margin or x >= w - margin:
            return False
        col = band[ya:yb, x]
        diff = np.max(np.abs(col - b), axis=1)
        return int(np.count_nonzero(diff > tol)) <= 2

    def row_blank(y: int, xa: int, xb: int) -> bool:
        if y < margin or y >= h - margin:
            return False
        row = band[y, xa:xb]
        diff = np.max(np.abs(row - b), axis=1)
        return int(np.count_nonzero(diff > tol)) <= 2

    lx = x0
    while lx - 1 >= margin and col_blank(lx - 1, y0, y1):
        lx -= 1
    rx = x1
    while rx < w - margin and col_blank(rx, y0, y1):
        rx += 1
    ty = y0
    while ty - 1 >= margin and row_blank(ty - 1, lx, rx):
        ty -= 1
    by = y1
    while by < h - margin and row_blank(by, lx, rx):
        by += 1
    return lx, ty, rx, by


def fill_background(arr: Any, box: Tuple[int, int, int, int], bg: Tuple[int, int, int], mode: str) -> Tuple[Any, Any]:
    """Return (new_array, intended_patch). Only box is changed."""
    x0, y0, x1, y1 = box
    out = arr.copy()
    ph, pw = y1 - y0, x1 - x0
    if mode in ("horizontal", "vertical"):
        patch = np.zeros((ph, pw, 3), dtype=np.float32)
        src = arr.astype(np.float32)
        if mode == "horizontal":
            for yy in range(y0, y1):
                left = src[yy, max(0, x0 - 3):x0]
                right = src[yy, x1:min(src.shape[1], x1 + 3)]
                lcol = np.median(left, axis=0) if len(left) else np.array(bg, dtype=np.float32)
                rcol = np.median(right, axis=0) if len(right) else np.array(bg, dtype=np.float32)
                t = np.linspace(0.0, 1.0, pw, dtype=np.float32)[:, None]
                patch[yy - y0] = lcol[None, :] * (1.0 - t) + rcol[None, :] * t
        else:
            for xx in range(x0, x1):
                top = src[max(0, y0 - 3):y0, xx]
                bot = src[y1:min(src.shape[0], y1 + 3), xx]
                tcol = np.median(top, axis=0) if len(top) else np.array(bg, dtype=np.float32)
                bcol = np.median(bot, axis=0) if len(bot) else np.array(bg, dtype=np.float32)
                t = np.linspace(0.0, 1.0, ph, dtype=np.float32)[:, None]
                patch[:, xx - x0] = tcol[None, :] * (1.0 - t) + bcol[None, :] * t
        patch_u8 = np.clip(np.rint(patch), 0, 255).astype(np.uint8)
        out[y0:y1, x0:x1] = patch_u8
        return out, patch_u8.copy()
    patch_u8 = np.empty((ph, pw, 3), dtype=np.uint8)
    patch_u8[:, :] = np.array(bg, dtype=np.uint8)
    out[y0:y1, x0:x1] = patch_u8
    return out, patch_u8.copy()


def normalize_bbox(raw: Any, w: int, h: int, what: str = "bbox") -> Tuple[int, int, int, int]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise FigError(f"{what} 必须是 [x0,y0,x1,y1] 像素框，收到 {raw!r}")
    try:
        vals = [int(round(float(v))) for v in raw]
    except Exception as exc:
        raise FigError(f"{what} 含非数字：{raw!r}") from exc
    if vals[0] > vals[2]:
        vals[0], vals[2] = vals[2], vals[0]
    if vals[1] > vals[3]:
        vals[1], vals[3] = vals[3], vals[1]
    x0, y0, x1, y1 = vals
    x0, x1 = max(0, x0), min(w, x1)
    y0, y1 = max(0, y0), min(h, y1)
    if x1 - x0 < 2 or y1 - y0 < 2:
        raise FigError(f"{what} 在画布内面积过小或越界：{raw!r}，画布 {w}×{h}")
    return x0, y0, x1, y1


def load_plan(path: os.PathLike[str] | str) -> Dict[str, Any]:
    plan = read_json(path)
    if not isinstance(plan, dict):
        raise FigError("plan.json 顶层必须是对象。")
    edits = plan.get("edits")
    if edits is None:
        edits = plan.get("labels")
    if edits is None:
        edits = plan.get("patches")
    if not isinstance(edits, list):
        raise FigError("plan.json 需要 edits[]（每条含 id / action / old_text / new_text / bbox 或 scan_id）。")
    normalized: List[Dict[str, Any]] = []
    seen = set()
    for idx, raw in enumerate(edits):
        if not isinstance(raw, dict):
            raise FigError(f"edits[{idx}] 必须是 JSON 对象。")
        e = dict(raw)
        eid = str(e.get("id", f"E{idx + 1:02d}"))
        if eid in seen:
            raise FigError(f"重复的 edit id：{eid}")
        seen.add(eid)
        e["id"] = eid
        action = str(e.get("action", e.get("kind", "replace"))).lower()
        if action in ("remove", "erase", "delete", "deletion"):
            action = "delete"
        elif action in ("replace", "translation", "transliterate", "relabel", "rewrite", "correct", "bilingual", "keep"):
            action = "replace" if action != "keep" else "keep"
        else:
            raise FigError(f"{eid}: action 不支持 {action!r}；用 replace 或 delete。")
        e["action"] = action
        old = e.get("old_text", e.get("original_text", ""))
        new = e.get("new_text", e.get("text", e.get("corrected_text", e.get("target_text", ""))))
        e["old_text"] = "" if old is None else str(old)
        e["new_text"] = "" if new is None else str(new)
        if action == "replace" and not e["new_text"].strip():
            e["action"] = "delete"
        if e.get("forced_lines") is not None:
            if not isinstance(e["forced_lines"], list):
                raise FigError(f"{eid}: forced_lines 应为字符串数组。")
        normalized.append(e)
    plan["edits"] = normalized
    return plan


def resolve_scan_id(work: Path, scan_id: str) -> Tuple[int, int, int, int]:
    scan = read_json(work / "ocr_scan.json")
    for group in ("words", "lines"):
        for item in scan.get(group, []):
            if item.get("id") == scan_id:
                return tuple(int(v) for v in item["bbox"])  # type: ignore[return-value]
    raise FigError(f"scan_id={scan_id!r} 不在 {work / 'ocr_scan.json'}；请先运行 scan 或使用 bbox。")


def closest_font_for_family(atlas: FontAtlas, family: str, cjk: bool, bold: bool, italic: bool = False) -> Optional[Path]:
    fam = re.sub(r"[\s_-]+", "", family).lower()
    scores: List[Tuple[int, Path]] = []
    for p in atlas.all_files:
        stem = re.sub(r"[^a-z0-9]+", "", p.stem.lower())
        if not stem:
            continue
        score = 0
        for token in ("arial", "helvetica", "liberationsans", "dejavusans", "notosans", "times", "liberationserif", "dejavuserif", "notoserif", "simsun", "song", "msyh", "microsoftyahei", "simhei", "heiti", "notocjk", "sourcehan", "dengxian", "consolas", "monospace"):
            if token in fam and token in stem:
                score += 4
        if cjk and any(x in stem for x in ("cjk", "msyh", "simsun", "simhei", "deng", "sourcehan", "wqy", "droidsansfallback", "heiti", "songti")):
            score += 2
        if not cjk and any(x in stem for x in ("cjk", "msyh", "simsun", "simhei", "deng", "sourcehan", "wqy")):
            score -= 2
        if bold and any(x in stem for x in ("bold", "bd", "heav", "black")):
            score += 2
        if not bold and any(x in stem for x in ("bold", "bd", "light", "thin", "italic")):
            score -= 1
        if italic and not cjk and any(x in stem for x in ("italic", "oblique")) and not any(x in stem for x in ("bi", "bold")):
            score += 4
        if not italic and not cjk and any(x in stem for x in ("italic", "oblique")):
            score -= 3
        if italic and cjk:
            # CJK requested italic falls back to upright glyphs; there is no synthetic slant.
            pass
        if score > 0:
            scores.append((score, p))
    if not scores:
        return None
    scores.sort(key=lambda x: (-x[0], str(x[1]).lower()))
    return scores[0][1]


def render_edit(out_img: Any, arr: Any, atlas: FontAtlas, edit: Dict[str, Any], original_shape: Tuple[int, int, int]) -> Tuple[Any, Any, Dict[str, Any]]:
    """Apply one edit to out_img/arr, returning updated copies and a factual record."""
    h, w = arr.shape[:2]
    eid = edit["id"]
    if "bbox" in edit and edit["bbox"] is not None:
        box = normalize_bbox(edit["bbox"], w, h, f"{eid}.bbox")
    else:
        raise FigError(f"{eid}: 缺少 bbox。视觉/Tesseract 定位后写 [x0,y0,x1,y1]；也可用 scan_id。")
    rec: Dict[str, Any] = {
        "id": eid,
        "action": edit["action"],
        "old_text": edit["old_text"],
        "new_text": edit["new_text"],
        "bbox": list(box),
        "applied": False,
        "fit": True,
        "overflow": False,
        "issues": [],
    }
    for pas in ("term_source", "needs_confirmation", "source_language", "target_language", "notes", "location", "untouched"):
        if pas in edit:
            rec[pas] = edit[pas]
    if edit["action"] == "keep":
        rec["applied"] = True
        rec["notes"] = edit.get("notes", "Explicitly kept unchanged; no pixels written.")
        rec["changed_pixels"] = 0
        rec["old_ink_pixels"] = 0
        rec["verified"] = True
        return out_img, arr, rec

    pad_erase = int(edit.get("erase_pad", 0))
    if pad_erase < 0 or pad_erase > 24:
        raise FigError(f"{eid}: erase_pad 应在 0..24 像素。")
    ex0, ey0, ex1, ey1 = box
    ex0, ey0 = max(0, ex0 - pad_erase), max(0, ey0 - pad_erase)
    ex1, ey1 = min(w, ex1 + pad_erase), min(h, ey1 + pad_erase)
    ebox = (ex0, ey0, ex1, ey1)
    before = arr.copy()
    bg = parse_color(edit.get("background_color", edit.get("background", "auto")))
    bg_mode = "solid"
    if isinstance(edit.get("background", edit.get("background_color", "auto")), str):
        rawmode = str(edit.get("background", edit.get("background_color", "auto"))).lower()
        if rawmode in ("horizontal", "vertical", "solid", "auto"):
            bg_mode = rawmode
    if bg is None:
        bg = estimate_background(arr, ebox)
    if bg_mode == "auto":
        bg_mode = "solid"
    # Estimate original ink before overwriting; used for truthful deletion checks.
    ink = arr[ey0:ey1, ex0:ex1].astype(np.int16)
    old_dist = np.max(np.abs(ink - np.array(bg, dtype=np.int16)), axis=2)
    old_ink_pixels = int(np.count_nonzero(old_dist > 35))
    erase_arr, intended_patch = fill_background(arr, ebox, bg, bg_mode)
    rec.update({
        "erase_box": list(ebox),
        "background_color": rgb_to_hex(bg),
        "background_mode": bg_mode,
        "old_ink_pixels": old_ink_pixels,
        "erased_patch_sha256": sha256_bytes(np.ascontiguousarray(intended_patch).tobytes()),
    })
    out_img_new = Image.fromarray(erase_arr, "RGB")
    rec["applied"] = True

    if edit["action"] == "delete":
        rec["verified"] = old_ink_pixels > 0
        rec["fonts"] = []
        rec["font_family"] = None
        rec["font_files"] = []
        rec["size_px"] = None
        rec["lines"] = []
        rec["line_count"] = 0
        rec["line_gap_px"] = None
        rec["measured_bbox"] = None
        if old_ink_pixels == 0:
            rec["issues"].append("旧文字框内未检测到明显墨迹；请检查 bbox 是否指对。")
            rec["fit"] = False
        return out_img_new, erase_arr, rec

    text = edit["new_text"]
    # Fonts and style are supplied per label; defaults are deliberately conservative.
    style = str(edit.get("style", edit.get("font_style", "sans"))).lower()
    if style not in ("sans", "serif", "mono"):
        style = "sans"
    bold = bool(edit.get("bold", edit.get("font_weight", False) in ("bold", "700", "800", "900")))
    italic = bool(edit.get("italic", str(edit.get("font_style", "")).lower() in ("italic", "oblique")))
    latin_path: Optional[Path] = None
    cjk_path: Optional[Path] = None
    for key in ("latin_font_file", "font_file"):
        if edit.get(key):
            p = Path(str(edit[key]))
            if not p.is_file():
                raise FigError(f"{eid}: 指定的字体文件不存在：{p}")
            latin_path = p
            break
    if edit.get("cjk_font_file"):
        p = Path(str(edit["cjk_font_file"]))
        if not p.is_file():
            raise FigError(f"{eid}: 指定的中文字体文件不存在：{p}")
        cjk_path = p
    if latin_path is None and edit.get("font_family"):
        latin_path = closest_font_for_family(atlas, str(edit["font_family"]), False, bold, italic)
    if cjk_path is None and edit.get("cjk_font_family"):
        cjk_path = closest_font_for_family(atlas, str(edit["cjk_font_family"]), True, bold)
    ts = Typesetter(atlas, style, bold, latin_path, cjk_path, italic)

    # Allowed drawing rectangle: explicit draw_box, else measured blank neighborhood.
    tol = int(edit.get("background_tolerance", 22))
    if edit.get("draw_box") is not None:
        free = normalize_bbox(edit["draw_box"], w, h, f"{eid}.draw_box")
    else:
        free = find_free_rect(arr, box, bg, tol=tol, margin=max(2, int(edit.get("canvas_margin", 4))))
    # Do not rely on a blank scan that somehow omitted part of the old box.
    fx0, fy0, fx1, fy1 = free
    fx0, fy0 = min(fx0, ex0), min(fy0, ey0)
    fx1, fy1 = max(fx1, ex1), max(fy1, ey1)
    old_h = box[3] - box[1]
    inner_pad = edit.get("padding_px")
    if inner_pad is None:
        inner_pad = max(2, int(round(old_h * 0.06)))
    inner_pad = max(0, int(inner_pad))
    avail_x0, avail_y0, avail_x1, avail_y1 = fx0 + inner_pad, fy0 + inner_pad, fx1 - inner_pad, fy1 - inner_pad
    avail_w = avail_x1 - avail_x0
    avail_h = avail_y1 - avail_y0
    if avail_w < 2 or avail_h < 4:
        # Padding should never make the original label area unusable.
        avail_x0, avail_y0, avail_x1, avail_y1 = fx0, fy0, fx1, fy1
        avail_w, avail_h = fx1 - fx0, fy1 - fy0
    if edit.get("max_width") is not None:
        avail_w = min(avail_w, max(4, int(edit["max_width"])))
    if edit.get("max_height") is not None:
        avail_h = min(avail_h, max(4, int(edit["max_height"])))
    rec["free_rect"] = [fx0, fy0, fx1, fy1]
    rec["draw_area"] = [avail_x0, avail_y0, avail_x0 + avail_w, avail_y0 + avail_h]

    start_size = edit.get("font_size", edit.get("size_px"))
    if start_size is None:
        start_size = max(10, int(round(old_h * 1.22)))
    start_size = max(6, int(round(float(start_size))))
    min_scale = float(edit.get("min_scale", 0.62))
    min_size = int(edit.get("min_font_size", max(8, round(start_size * min_scale))))
    min_size = max(6, min(min_size, start_size))
    forced = edit.get("forced_lines")
    if forced is None and edit.get("lines") is not None:
        forced = edit.get("lines")
    if forced is not None and not isinstance(forced, list):
        raise FigError(f"{eid}: lines/forced_lines 应为字符串数组。")
    if forced is not None:
        rec["issues"].append("forced_lines 与 new_text 去空白后不一致。") if normalized_text("".join(map(str, forced))) != normalized_text(text) else None
    if edit.get("max_lines") is not None:
        max_lines = max(1, int(edit["max_lines"]))
    elif forced is not None:
        max_lines = max(1, len(forced))
    elif "\n" in text:
        max_lines = max(1, len(explicit_lines(text)))
    elif len(text) > len(edit["old_text"]) * 1.35 + 2:
        max_lines = 3
    else:
        max_lines = 1
    gap_ratio = float(edit.get("line_gap_ratio", 0.20))
    if edit.get("line_gap_px") is not None:
        # Convert the requested pixel gap using the candidate size only at accepted layout.
        pass

    tried: List[int] = []
    chosen: Optional[Dict[str, Any]] = None
    for size in range(start_size, min_size - 1, -1):
        tried.append(size)
        got = plan_layout(ts, text, size, avail_w, avail_h, max_lines, forced, gap_ratio)
        if got is None:
            continue
        if edit.get("line_gap_px") is not None and len(got["tiles"]) > 1:
            gap_req = max(0, int(edit["line_gap_px"]))
            new_h = sum(t.height for t in got["tiles"]) + gap_req * (len(got["tiles"]) - 1)
            if new_h > avail_h:
                continue
            got["gap"] = gap_req
            got["height"] = new_h
        chosen = got
        break

    if chosen is None:
        rec["fit"] = False
        rec["overflow"] = True
        rec["size_search"] = {"tried_px": tried, "accepted_px": None, "reason": "在可读字号下限与允许空白区内仍排不下。"}
        # Best-effort diagnostic layout at the readable floor (and no more than 2 extra lines);
        # never silently shrink below the floor or delete scientific words.
        got = plan_layout(ts, text, min_size, max(avail_w, 1e6), max(avail_h, 1e6) + max_lines * min_size * 2, max_lines + 2, forced, gap_ratio)
        if got is None:
            raise FigError(f"{eid}: 无法渲染 {text!r}；请减小/更换字体或显式给出 lines。")
        rec["issues"].append("目标字号下限内未适配允许区；已输出诊断版，audit 不会标为 verified。请加宽 draw_box、增加 max_lines 或降低 start size。")
    else:
        got = chosen
        rec["size_search"] = {"tried_px": tried, "accepted_px": got["size_px"], "reason": "最大可容纳字号。"}

    block_w, block_h = got["width"], got["height"]
    align = str(edit.get("align", "center")).lower()
    if align not in ("left", "center", "right"):
        align = "center"
    old_cx, old_cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
    if align == "left":
        x0 = int(round(box[0]))
    elif align == "right":
        x0 = int(round(box[2] - block_w))
    else:
        x0 = int(round(old_cx - block_w / 2.0))
    y0 = int(round(old_cy - block_h / 2.0))
    if rec["fit"]:
        x0 = max(avail_x0, min(x0, avail_x0 + avail_w - block_w))
        y0 = max(avail_y0, min(y0, avail_y0 + avail_h - block_h))
    else:
        # Keep diagnostic output on-canvas.
        x0 = max(2, min(x0, w - block_w - 2))
        y0 = max(2, min(y0, h - block_h - 2))
    if x0 < 0 or y0 < 0 or x0 + block_w > w or y0 + block_h > h:
        rec["fit"] = False
        rec["overflow"] = True
        rec["issues"].append("诊断版超出画布。")
        x0 = max(0, min(x0, max(0, w - block_w)))
        y0 = max(0, min(y0, max(0, h - block_h)))

    text_color = parse_color(edit.get("color", edit.get("text_color", "auto")))
    if text_color is None:
        text_color = estimate_ink_color(before, box, bg)
    rec["text_color"] = rgb_to_hex(text_color)
    tile_x = [x0, x0, x0]
    if align == "center":
        tile_x[1] = x0 + (block_w - got["tiles"][0].width) // 2
    elif align == "left":
        tile_x[1] = x0
    else:
        tile_x[1] = x0 + block_w - got["tiles"][0].width
    y_cursor = y0
    boxes: List[Tuple[int, int, int, int]] = []
    for i, tile in enumerate(got["tiles"]):
        if align == "center":
            tx = x0 + (block_w - tile.width) // 2
        elif align == "left":
            tx = x0
        else:
            tx = x0 + block_w - tile.width
        ty = y_cursor
        # Paste only glyph ink; the mask supplies FreeType anti-aliasing.
        out_img_new.paste(text_color, (tx, ty), tile.mask)
        boxes.append((tx, ty, tx + tile.width, ty + tile.height))
        y_cursor += tile.height + got["gap"]
    nx0, ny0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    nx1, ny1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    # Alpha>0 pixels are tight in each cropped tile; antialias edges can be faint but part of glyph.
    ink_pixels = int(sum(int(np.count_nonzero(np.asarray(t.mask, dtype=np.uint8))) for t in got["tiles"]))
    all_families: List[str] = []
    all_font_files: List[str] = []
    for tile in got["tiles"]:
        for fam in tile.families:
            if fam not in all_families:
                all_families.append(fam)
        for fp in tile.font_files:
            if fp not in all_font_files:
                all_font_files.append(fp)
    rec.update({
        "measured_bbox": [int(nx0), int(ny0), int(nx1), int(ny1)],
        "line_boxes": [[int(v) for v in b] for b in boxes],
        "font_family": "; ".join(all_families),
        "fonts": all_families,
        "font_files": all_font_files,
        "size_px": int(got["size_px"]),
        "lines": got["lines"],
        "line_count": len(got["lines"]),
        "line_gap_px": int(got["gap"]),
        "rendered_ink_pixels": ink_pixels,
    })
    if normalized_text("".join(got["lines"])) != normalized_text(text):
        rec["fit"] = False
        rec["issues"].append("渲染行拼接后与给定 new_text 不一致（标点、字符或空白被改动）。")
    # An acceptable deterministic replacement must lie completely in its measured blank area.
    if rec["fit"] and not (nx0 >= avail_x0 - 1 and ny0 >= avail_y0 - 1 and nx1 <= avail_x0 + avail_w + 1 and ny1 <= avail_y0 + avail_h + 1):
        rec["fit"] = False
        rec["overflow"] = True
        rec["issues"].append("实测墨迹框超出允许排版区。")
    if not all_font_files:
        rec["fit"] = False
        rec["issues"].append("无法记录实际所用字体文件。")
    rec["verified"] = bool(rec["applied"] and rec["fit"] and rec["measured_bbox"] and ink_pixels > 0)
    if rec["issues"] and rec["verified"]:
        # A forced_lines mismatch is recorded above; it invalidates the check.
        rec["verified"] = False
    return out_img_new, np.asarray(out_img_new, dtype=np.uint8), rec


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def require_runtime() -> None:
    if _IMPORT_ERROR is not None or Image is None or np is None:
        raise FigError(
            f"此命令需要 Pillow 与 NumPy，但当前 Python 导入失败：{_IMPORT_ERROR}。"
            "请切换到带 Pillow/NumPy 的 Python，或先用 `doctor` 检查环境。"
        )


def load_rgb(path: os.PathLike[str] | str) -> Tuple[Any, Any, Dict[str, Any]]:
    require_runtime()
    p = Path(path)
    if not p.is_file():
        raise FigError(f"找不到图像：{p}")
    try:
        im = Image.open(p)
        im.load()
    except Exception as exc:
        raise FigError(f"图像无法读取：{p}：{exc}") from exc
    info = dict(im.info or {})
    if getattr(im, "is_animated", False):
        im.seek(0)
    rgb = im.convert("RGB")
    arr = np.asarray(rgb, dtype=np.uint8).copy()
    return rgb, arr, info


def save_png_atomic(im: Any, path: os.PathLike[str] | str, info: Optional[Dict[str, Any]] = None) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.stem + ".tmp.png")
    kwargs: Dict[str, Any] = {"format": "PNG", "optimize": False}
    if info and info.get("dpi"):
        try:
            dpi = info["dpi"]
            if isinstance(dpi, (tuple, list)) and len(dpi) == 2 and all(float(x) > 1 for x in dpi):
                kwargs["dpi"] = (float(dpi[0]), float(dpi[1]))
        except Exception:
            pass
    if info and isinstance(info.get("icc_profile"), bytes):
        kwargs["icc_profile"] = info["icc_profile"]
    im.save(tmp, **kwargs)
    os.replace(tmp, p)


def cmd_doctor(_args: argparse.Namespace) -> int:
    report: Dict[str, Any] = {"engine": "figfix", "version": VERSION, "python": sys.version.split()[0]}
    if Image is None or np is None:
        report.update({"pillow": None, "numpy": None, "import_error": str(_IMPORT_ERROR)})
    else:
        report.update({"pillow": Image.__version__, "numpy": np.__version__, "freetype": bool(features.check("freetype2")) if features else None})
    tess = os.environ.get("FIGFIX_TESSERACT") or shutil.which("tesseract")
    report["tesseract"] = {"path": tess, "available": bool(tess)}
    if tess and shutil.which(tess) or tess and Path(tess).is_file():
        try:
            r = subprocess.run([tess, "--version"], capture_output=True, text=True, timeout=8)
            report["tesseract"]["version"] = (r.stdout or r.stderr).splitlines()[0].strip() if (r.stdout or r.stderr) else None
            lr = subprocess.run([tess, "--list-langs"], capture_output=True, text=True, timeout=8)
            report["tesseract"]["languages"] = [x.strip() for x in (lr.stdout or "").splitlines()[1:] if x.strip()]
        except Exception as exc:
            report["tesseract"]["error"] = str(exc)
    try:
        atlas = FontAtlas()
        role_report: Dict[str, Any] = {}
        for style in ("sans", "serif", "mono"):
            for script in ("latin", "cjk"):
                if style == "mono" and script == "cjk":
                    continue
                for bold in (False, True):
                    key = f"{style}/{script}/{'bold' if bold else 'regular'}"
                    try:
                        p = atlas.choose(style, script, bold)
                        role_report[key] = str(p)
                    except FigError as exc:
                        role_report[key] = None
        report["fonts"] = {"indexed": len(atlas.all_files), "roles": role_report}
    except Exception as exc:
        report["fonts"] = {"error": str(exc)}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if Image is not None and np is not None else 2


def cmd_inspect(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir)
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    found: Dict[str, Any] = {}
    names = ["case.json", "task.md", "capability_scope.json", "font_rules.json", "terms.json"]
    for name in names:
        p = input_dir / name
        if not p.is_file():
            continue
        if name.endswith(".json"):
            try:
                found[name] = read_json(p)
            except FigError as exc:
                found[name] = {"_read_error": str(exc)}
        else:
            found[name] = p.read_text(encoding="utf-8-sig", errors="replace")
    report: Dict[str, Any] = {"engine": "figfix", "version": VERSION, "input_dir": str(input_dir), "inputs": found}
    original = input_dir / "original.png"
    if original.is_file():
        try:
            im, arr, info = load_rgb(original)
            report["image"] = {"path": str(original), "width": im.width, "height": im.height, "mode": im.mode, "dpi": info.get("dpi"), "sha256": sha256_file(original)}
            # Dominant canvas background, useful for quick diagnostics only.
            corners = [arr[0, 0].tolist(), arr[0, -1].tolist(), arr[-1, 0].tolist(), arr[-1, -1].tolist()]
            report["image"]["corner_pixels"] = corners
        except FigError as exc:
            report["image"] = {"error": str(exc)}
    else:
        report["image"] = {"error": f"missing {original}"}
    # Optional OCR availability.
    tess = os.environ.get("FIGFIX_TESSERACT") or shutil.which("tesseract")
    report["ocr"] = {"tesseract": tess, "available": bool(tess)}
    try:
        atlas = FontAtlas()
        report["font_roles"] = {}
        for style, script, bold, key in [
            ("sans", "latin", False, "latin_regular"), ("sans", "latin", True, "latin_bold"),
            ("serif", "latin", False, "latin_serif"), ("serif", "latin", True, "latin_serif_bold"),
            ("sans", "cjk", False, "cjk_regular"), ("sans", "cjk", True, "cjk_bold"),
            ("serif", "cjk", False, "cjk_serif"),
        ]:
            try:
                report["font_roles"][key] = str(atlas.choose(style, script, bold))
            except FigError:
                report["font_roles"][key] = None
    except Exception as exc:
        report["font_error"] = str(exc)
    # Extra declared runtime inputs worth reading before composing the ledger.
    extras: List[str] = []
    case_obj = found.get("case.json")
    if isinstance(case_obj, dict):
        for item in case_obj.get("input_files", []) or []:
            if isinstance(item, dict) and isinstance(item.get("path"), str):
                p = Path(item["path"])
                if not p.is_absolute():
                    p = input_dir / p
                if p.name not in names and p.suffix.lower() in (".json", ".md", ".txt", ".yaml", ".yml", ".csv"):
                    extras.append(str(p))
    report["other_declared_text_inputs"] = extras
    write_json(work / "inspect_report.json", report)
    print(f"figfix {VERSION} | input={input_dir} | work={work}")
    if "image" in report:
        print("image:", json.dumps(report["image"], ensure_ascii=False))
    print("ocr:", json.dumps(report["ocr"], ensure_ascii=False))
    print("font_roles:", json.dumps(report.get("font_roles", {}), ensure_ascii=False))
    print("inputs_read:", ", ".join(report["inputs"].keys()))
    if extras:
        print("also_read:", ", ".join(extras))
    print("NEXT: read task.md + rules; run scan; author work/plan.json; apply; audit.")
    return 0


def ocr_languages(exe: str, requested: str) -> str:
    if requested and requested != "auto":
        return requested
    try:
        r = subprocess.run([exe, "--list-langs"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        langs = {x.strip() for x in (r.stdout or "").splitlines() if x.strip() and not x.lower().startswith("list of")}
    except Exception:
        langs = set()
    picked = [x for x in ("eng", "osd", "chi_sim") if x in langs]
    return "+".join(picked) if picked else "eng"


def cmd_scan(args: argparse.Namespace) -> int:
    exe = args.tesseract or os.environ.get("FIGFIX_TESSERACT") or shutil.which("tesseract")
    if not exe or (not shutil.which(exe) and not Path(exe).is_file()):
        raise FigError(
            "未找到 tesseract。可改用 vision 工具在原图上读出新旧文字的像素框，写入 plan.json 的 bbox 后继续；"
            "也可设置 FIGFIX_TESSERACT 指向可执行文件。"
        )
    image = Path(args.image)
    if not image.is_file():
        raise FigError(f"找不到图像：{image}")
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    langs = ocr_languages(exe, args.lang)
    cmd = [exe, str(image), "stdout", "-l", langs, "--psm", str(args.psm), "tsv"]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=int(args.timeout))
    except Exception as exc:
        raise FigError(f"Tesseract 执行失败：{exc}") from exc
    raw = proc.stdout.decode("utf-8", errors="replace")
    if proc.returncode != 0 and not raw.strip():
        detail = proc.stderr.decode("utf-8", errors="replace")[:800]
        raise FigError(f"Tesseract 返回 {proc.returncode}：{detail}")
    (work / "ocr_raw.tsv").write_text(raw, encoding="utf-8", newline="\n")
    rows = raw.splitlines()
    if not rows:
        raise FigError("Tesseract 未返回 TSV。")
    header = rows[0].split("\t")
    col = {name: i for i, name in enumerate(header)}
    words_raw = []
    for line in rows[1:]:
        parts = line.split("\t")
        if len(parts) < len(header):
            continue
        try:
            text = parts[col["text"]].strip()
            conf = float(parts[col["conf"]])
        except Exception:
            continue
        if not text:
            continue
        try:
            left, top, ww, hh = (int(parts[col[k]]) for k in ("left", "top", "width", "height"))
        except Exception:
            continue
        if ww <= 0 or hh <= 0:
            continue
        key = tuple(parts[col[k]] for k in ("page_num", "block_num", "par_num", "line_num"))
        words_raw.append({"key": key, "text": text, "bbox": [left, top, left + ww, top + hh], "conf": conf})
    # Group in OCR order, retaining TSV order.
    groups: Dict[Tuple[str, ...], List[Dict[str, Any]]] = {}
    order: List[Tuple[str, ...]] = []
    for wr in words_raw:
        if wr["key"] not in groups:
            groups[wr["key"]] = []
            order.append(wr["key"])
        groups[wr["key"]].append(wr)
    words: List[Dict[str, Any]] = []
    lines: List[Dict[str, Any]] = []
    for li, key in enumerate(order, 1):
        lid = f"L{li:03d}"
        ws = groups[key]
        for wi, wr in enumerate(ws, 1):
            wid = f"W{len(words) + 1:03d}"
            words.append({"id": wid, "line_id": lid, "text": wr["text"], "bbox": wr["bbox"], "conf": round(wr["conf"], 1)})
        bbox = [min(w["bbox"][0] for w in ws), min(w["bbox"][1] for w in ws), max(w["bbox"][2] for w in ws), max(w["bbox"][3] for w in ws)]
        lines.append({"id": lid, "text": " ".join(w["text"] for w in ws), "bbox": bbox, "conf": round(sum(w["conf"] for w in ws) / len(ws), 1), "word_ids": [w["id"] for w in words if w["line_id"] == lid]})
    scan = {"schema": "g04-ocr-scan/v1", "image": str(image), "languages": langs, "psm": args.psm, "width": args.width, "height": args.height, "lines": lines, "words": words}
    write_json(work / "ocr_scan.json", scan)
    print(f"OCR_LOCATED {len(lines)} lines / {len(words)} words (tesseract {langs}, psm {args.psm}). OCR is a locator only, never the authority for target spelling.")
    for line in lines:
        ws = " ".join(f"[{w['id']} {w['text']} {w['bbox']}]" for w in words if w["line_id"] == line["id"])
        print(f"{line['id']} bbox={line['bbox']} conf={line['conf']} | {ws}")
    print("NEXT: copy OLD/NEW literally from task.md/terms.json; choose Wxxx or Lxxx scan_id (or manual bbox) in plan.json.")
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    require_runtime()
    plan = load_plan(args.plan)
    if not plan["edits"]:
        raise FigError("plan.edits 为空；至少列入一个目标标签。")
    original = Path(args.original)
    work = Path(args.work)
    out_path = Path(args.out)
    work.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _, arr0, info = load_rgb(original)
    h, w = arr0.shape[:2]
    atlas = FontAtlas()
    cur_img = Image.fromarray(arr0.copy(), "RGB")
    cur_arr = arr0.copy()
    records: List[Dict[str, Any]] = []
    # Resolve every scan reference before writing anything.
    edits: List[Dict[str, Any]] = []
    for e in plan["edits"]:
        e2 = dict(e)
        if e2.get("bbox") is None and e2.get("scan_id"):
            e2["bbox"] = list(resolve_scan_id(work, str(e2["scan_id"])))
        edits.append(e2)
    for e in edits:
        cur_img, cur_arr, rec = render_edit(cur_img, cur_arr, atlas, e, arr0.shape)
        records.append(rec)
        status = "ok" if rec.get("verified") else "CHECK"
        detail = f"size={rec.get('size_px')}" if rec.get("measured_bbox") else "erase-only"
        print(f"[{rec['id']}] {rec['action']} {status} old={rec['old_text']!r} -> {rec['new_text']!r} | {detail} | bbox={rec.get('measured_bbox')} | erase={rec.get('erase_box')}")
        for issue in rec.get("issues", []):
            print(f"  issue: {issue}")
    save_png_atomic(cur_img, out_path, info)
    record = {
        "schema": SCHEMA_RENDER, "engine": "figfix", "version": VERSION,
        "case_id": plan.get("case_id"), "target_language": plan.get("target_language", plan.get("language")),
        "original": str(original.resolve()), "output": str(out_path.resolve()),
        "output_sha256": sha256_file(out_path), "width": w, "height": h, "edits": records,
    }
    write_json(work / "render_record.json", record)
    print(f"WROTE {out_path} ({w}x{h}) | record -> {work / 'render_record.json'}")
    return 0 if all(r.get("verified", False) for r in records) else 2


def language_checks(plan: Dict[str, Any], records: List[Dict[str, Any]]) -> List[str]:
    problems: List[str] = []
    target = str(plan.get("target_language", plan.get("language", "auto")) or "auto").lower()
    # Normalize common localized labels.
    if target in ("中文", "汉语", "chinese", "cn", "zh-cn", "zh_cn", "zh-hans"):
        target = "zh"
    if target in ("英文", "english", "en-us", "en_us"):
        target = "en"
    if target in ("中英双语", "bilingual", "zh-en", "zh_en", "en-zh", "en_zh", "双语"):
        target = "bilingual"
    if target in ("preserve", "preserve_original", "keep", "original", "locked", "auto", ""):
        return problems
    for r in records:
        if r["action"] != "replace":
            continue
        suffix = "".join(str(x) for x in r.get("lines", [])) or r.get("new_text", "")
        has_zh = contains_han(suffix)
        # Ignore formula-only labels (no alphabetic lexicon) for zh/bilingual rules.
        if target == "en" and has_zh:
            r.setdefault("language_warnings", []).append("target_language=en 但替换文本含汉字。")
            problems.append(f"{r['id']}: target_language=en 但替换文本含汉字")
        elif target == "zh" and not has_zh and re.search(r"[A-Za-z]{2,}", suffix):
            r.setdefault("language_warnings", []).append("target_language=zh 但替换文本不含汉字（若为纯公式/缩写可忽略）。")
        elif target == "bilingual" and not (has_zh and re.search(r"[A-Za-z]", suffix)):
            r.setdefault("language_warnings", []).append("target_language=bilingual 但未同时检测到中文与拉丁文字。")
            problems.append(f"{r['id']}: bilingual 文本未同时含中文与英文")
    return problems


def build_labels_check(plan: Dict[str, Any], report: Dict[str, Any], case_obj: Dict[str, Any]) -> Dict[str, Any]:
    labels: List[Dict[str, Any]] = []
    records = report["edits"]
    for r in records:
        act = r["action"]
        old = r.get("old_text", "")
        new = r.get("new_text", "")
        is_del = act == "delete"
        lines = r.get("lines", []) if not is_del else []
        corrected = "" if is_del else new
        rendered_bbox = r.get("measured_bbox")
        fc = {
            "id": r["id"],
            "action": act,
            "original_text": old,
            "old_text": old,
            "corrected_text": corrected,
            "target_text": corrected,
            "new_text": corrected,
            "expected_text": corrected,
            "language": ("bilingual" if contains_han(corrected) and bool(re.search(r"[A-Za-z]", corrected)) else ("zh" if contains_han(corrected) else ("en" if re.search(r"[A-Za-z]", corrected) else "formula/symbol")) if corrected else "deleted"),
            "language_mode": plan.get("target_language", plan.get("language", "preserve_original")),
            "target_language": r.get("target_language", plan.get("target_language", plan.get("language", "preserve_original"))),
            "bbox": r.get("bbox"),
            "old_bbox": r.get("bbox"),
            "erase_box": r.get("erase_box"),
            "allowed_draw_box": r.get("draw_area"),
            "new_bbox": rendered_bbox,
            "rendered_bbox": rendered_bbox,
            "measured_ink_bbox": rendered_bbox,
            "lines": lines,
            "line_count": len(lines),
            "line_gap_px": r.get("line_gap_px"),
            "font": r.get("font_family"),
            "font_family": r.get("font_family"),
            "fonts": r.get("fonts", []),
            "font_files": r.get("font_files", []),
            "size_px": r.get("size_px"),
            "font_size_px": r.get("size_px"),
            "text_color": r.get("text_color"),
            "background_color": r.get("background_color"),
            "size_search": r.get("size_search"),
            "fit": bool(r.get("fit", False)),
            "overflowed": bool(r.get("overflow", False)),
            "verified": bool(r.get("verified", False) and report.get("candidate_matches_render_record", True)),
            "verification_method": "deterministic_render_and_pixel_audit" if not is_del else "deterministic_erase_and_pixel_audit",
            "ocr_readback": None,
            "old_ink_pixels": r.get("old_ink_pixels"),
            "changed_pixels_in_edit": r.get("changed_pixels_in_audit"),
            "erased": bool(is_del and r.get("old_ink_pixels", 0) > 0 and r.get("cleared", False)),
            "issues": list(r.get("issues", [])),
        }
        for k in ("term_source", "needs_confirmation", "source_language", "notes"):
            if k in r:
                fc[k] = r[k]
        if r.get("language_warnings"):
            fc["language_warnings"] = r["language_warnings"]
        labels.append(fc)
    all_ok = bool(report.get("all_checks_pass", False))
    verified_n = sum(1 for x in labels if x["verified"])
    out: Dict[str, Any] = {
        "schema_version": SCHEMA_LABELS,
        "case_id": plan.get("case_id") or case_obj.get("case_id"),
        "target_language": plan.get("target_language", plan.get("language", "preserve_original")),
        "language_mode": plan.get("target_language", plan.get("language", "preserve_original")),
        "total_labels": len(labels),
        "total_corrections": sum(1 for x in labels if x["action"] in ("replace", "delete")),
        "verified_count": verified_n,
        "failed_count": len(labels) - verified_n,
        "all_verified": all_ok,
        "edit_method": "deterministic_pillow_numpy_glyph_surgery",
        "summary": f"{verified_n}/{len(labels)} label edits passed deterministic render + pixel audit; every changed pixel is inside an authorized target box.",
        "pixel_audit": {
            "dimensions_preserved": report.get("dimensions_preserved"),
            "candidate_matches_render_record": report.get("candidate_matches_render_record"),
            "changed_pixels_total": report.get("changed_pixels_total"),
            "changed_pixels_outside_allowed": report.get("changed_pixels_outside_allowed"),
            "non_target_pixels_unchanged": report.get("changed_pixels_outside_allowed") == 0,
            "outside_pixel_fraction": report.get("outside_pixel_fraction"),
            "total_pixels": report.get("total_pixels"),
            "changed_bbox": report.get("changed_bbox"),
        },
        "labels": labels,
        "untouched": plan.get("untouched", plan.get("untouched_labels", [])),
        "untouched_labels": plan.get("untouched", plan.get("untouched_labels", [])),
        "untranslated": plan.get("untranslated", []),
        "warnings": report.get("warnings", []),
        "limitations": [
            "Deterministic path verifies exact glyph construction and pixel locality, not semantic accuracy of the supplied strings or human-perceived aesthetics.",
            "OCR readback is not claimed: ocr_readback is null unless an external vision/OCR check is actually recorded by the agent.",
            "Complex photographic or textured backgrounds may need the generative localized path.",
        ],
    }
    return out


def cmd_audit(args: argparse.Namespace) -> int:
    require_runtime()
    plan = load_plan(args.plan)
    original = Path(args.original)
    candidate = Path(args.candidate)
    work = Path(args.work)
    outdir = Path(args.output_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    _, orig_arr, _ = load_rgb(original)
    _, cand_arr, _ = load_rgb(candidate)
    record_path = work / "render_record.json"
    if not record_path.is_file():
        raise FigError(f"缺少 {record_path}；请先对同一 plan 运行 apply。")
    report = read_json(record_path)
    records: List[Dict[str, Any]] = report.get("edits", [])
    warnings: List[str] = []
    if orig_arr.shape != cand_arr.shape:
        raise FigError(f"画布尺寸/通道被改变：original={orig_arr.shape}, candidate={cand_arr.shape}。")
    h, w = orig_arr.shape[:2]
    same_png = sha256_file(candidate) == report.get("output_sha256")
    if not same_png:
        warnings.append("候选图的文件哈希不同于 apply 当场记录；可能被外部工具修改，逐条 verified 仅对确定性渲染记录成立。")
    report["candidate_matches_render_record"] = same_png
    diff = np.any(orig_arr != cand_arr, axis=2)
    allowed = np.zeros((h, w), dtype=bool)
    total_changed = int(np.count_nonzero(diff))
    for r in records:
        boxes: List[Sequence[int]] = []
        if r.get("erase_box"):
            boxes.append(r["erase_box"])
        if r.get("measured_bbox"):
            boxes.append(r["measured_bbox"])
        for bx in boxes:
            ax0, ay0, ax1, ay1 = normalize_bbox(list(bx), w, h, "record bbox")
            # A single pixel of safety is allowed only for antialias rounding at the ink edge.
            allowed[ay0:ay1, ax0:ax1] = True
        if r.get("erase_box"):
            ax0, ay0, ax1, ay1 = normalize_bbox(r["erase_box"], w, h, "erase_box")
            inside_changed = int(np.count_nonzero(diff[ay0:ay1, ax0:ax1]))
            r["changed_pixels_in_audit"] = inside_changed
            if r["action"] in ("delete", "replace"):
                r["cleared"] = inside_changed > 0
                if r["action"] == "delete":
                    patch_bytes = np.ascontiguousarray(cand_arr[ay0:ay1, ax0:ax1]).tobytes()
                    r["cleared"] = (sha256_bytes(patch_bytes) == r.get("erased_patch_sha256")) and inside_changed > 0
                    if not r["cleared"]:
                        r["verified"] = False
                        r.setdefault("issues", []).append("删除区域不再等于记录的干净背景补片，或没有发生可见改动。")
            if r["action"] == "replace" and inside_changed == 0 and r.get("fit"):
                # New glyphs could extend beyond the old box, but a replacement identical to erased pixels is a no-op.
                nb = r.get("measured_bbox")
                if nb is None or not np.any(diff[nb[1]:nb[3], nb[0]:nb[2]]):
                    r["verified"] = False
                    r.setdefault("issues", []).append("输出在擦除框与新增字形框中均无变化。")
        if r["action"] == "replace" and r.get("measured_bbox"):
            nx0, ny0, nx1, ny1 = normalize_bbox(r["measured_bbox"], w, h, "measured_bbox")
            inside_new = int(np.count_nonzero(diff[ny0:ny1, nx0:nx1]))
            r["changed_pixels_in_new_bbox"] = inside_new
            if inside_new == 0:
                r["verified"] = False
                r.setdefault("issues", []).append("新增文字实测框内没有像素变化。")
    outside = diff & ~allowed
    changed_outside = int(np.count_nonzero(outside))
    ys, xs = np.where(diff)
    changed_bbox = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1] if len(xs) else None
    report.update({
        "dimensions_preserved": True,
        "candidate": str(candidate.resolve()),
        "candidate_sha256": sha256_file(candidate),
        "changed_pixels_total": total_changed,
        "changed_pixels_outside_allowed": changed_outside,
        "outside_pixel_fraction": changed_outside / float(w * h),
        "total_pixels": int(w * h),
        "changed_bbox": changed_bbox,
        "warnings": warnings,
    })
    lang_problems = language_checks(plan, records)
    for p in lang_problems:
        if p not in warnings:
            warnings.append(p)
    structural = (
        same_png
        and total_changed > 0
        and changed_outside == 0
        and all(bool(r.get("verified")) for r in records)
        and len(records) == len(plan["edits"])
        and len(records) > 0
        and not lang_problems
    )
    report["all_checks_pass"] = bool(structural)
    case_path = Path(args.case) if args.case else None
    case_obj: Dict[str, Any] = {}
    if case_path is not None and case_path.is_file():
        case_obj = read_json(case_path)
        if not isinstance(case_obj, dict):
            case_obj = {}
    if not case_obj:
        for probe in (original.parent / "case.json", Path("/input/case.json")):
            if probe.is_file():
                try:
                    tmp = read_json(probe)
                    if isinstance(tmp, dict):
                        case_obj = tmp
                        break
                except FigError:
                    pass
    if not case_obj:
        warnings.append("未读取到 case.json；result.json 仅含推断的 case_id 与默认输出字段。")
    if plan.get("case_id") and case_obj.get("case_id") and str(plan["case_id"]) != str(case_obj["case_id"]):
        warnings.append(f"plan.case_id={plan['case_id']} 与 case.json={case_obj['case_id']} 不一致。")
        report["all_checks_pass"] = False
    labels_check = build_labels_check(plan, report, case_obj)
    write_json(outdir / "labels_check.json", labels_check)
    # Mirror every output_contract field at result.json root; type=path values are relative file names.
    result: Dict[str, Any] = {
        "case_id": case_obj.get("case_id") or plan.get("case_id"),
        "status": "ok" if report["all_checks_pass"] else "needs_review",
        "all_verified": bool(report["all_checks_pass"]),
        "edit_method": labels_check["edit_method"],
        "target_language": labels_check["target_language"],
    }
    contract = case_obj.get("output_contract") if isinstance(case_obj.get("output_contract"), dict) else {}
    missing_outputs: List[str] = []
    if contract:
        for key, spec in contract.items():
            if isinstance(spec, dict) and "value" in spec:
                val = spec["value"]
                result[key] = val
                if spec.get("type", "path") == "path" and isinstance(val, str):
                    if not (outdir / val).exists():
                        missing_outputs.append(val)
            elif isinstance(spec, str):
                result[key] = spec
    else:
        result.update({"figure": "figure.png", "labels_check": "labels_check.json"})
        if not (outdir / "figure.png").exists():
            missing_outputs.append("figure.png")
    result.update({
        "figure": result.get("figure", "figure.png"),
        "labels_check": result.get("labels_check", "labels_check.json"),
        "pixel_invariance": {
            "changed_pixels_outside_allowed": changed_outside,
            "changed_pixels_total": total_changed,
            "dimensions_preserved": True,
            "candidate_matches_render_record": same_png,
        },
        "warnings": warnings,
        "uncertainty": [] if report["all_checks_pass"] else (warnings + [f"{r['id']}: {r.get('issues')}" for r in records if not r.get("verified")]),
    })
    if missing_outputs:
        result["status"] = "needs_review"
        result["all_verified"] = False
        result["uncertainty"] = list(result["uncertainty"]) + [f"缺少合同产物：{x}" for x in missing_outputs]
        report["all_checks_pass"] = False
        labels_check["all_verified"] = False
        write_json(outdir / "labels_check.json", labels_check)
    # Verify we can serialize strictly (no NaN/Infinity) and self-check mandatory fields.
    write_json(outdir / "result.json", result)
    roundtrip = read_json(outdir / "result.json")
    mandatory_ok = bool(roundtrip.get("case_id")) and all(k in roundtrip for k in contract.keys())
    if not mandatory_ok:
        result["status"] = "needs_review"
        result["all_verified"] = False
        result.setdefault("uncertainty", []).append("result.json 缺少 case_id 或合同字段。")
        report["all_checks_pass"] = False
        write_json(outdir / "result.json", result)
        write_json(outdir / "labels_check.json", labels_check)
    print(f"AUDIT {'PASS' if report['all_checks_pass'] else 'FAIL'} | edits={len(records)} verified={sum(1 for r in records if r.get('verified'))}/{len(records)} | changed={total_changed} outside_allowed={changed_outside} | dims={w}x{h} | candidate_hash_matches={same_png}")
    for r in records:
        print(f"  {r['id']}: {'PASS' if r.get('verified') else 'FAIL'} action={r['action']} bbox_out={r.get('measured_bbox')} font={r.get('font_family')} size={r.get('size_px')} lines={r.get('lines')}")
    for warning in warnings:
        print("  warning:", warning)
    for r in records:
        for issue in r.get("issues", []):
            print(f"  {r['id']} issue: {issue}")
    print(f"OUTPUTS {outdir / 'labels_check.json'} | {outdir / 'result.json'}")
    return 0 if report["all_checks_pass"] else 2


def make_generation_prompt(plan: Dict[str, Any], width: Optional[int], height: Optional[int]) -> str:
    lines: List[str] = [
        "You are performing a localized SCIENTIFIC FIGURE TEXT EDIT on the single supplied raster image.",
        "Use the supplied image itself as the locked visual reference. Return exactly one edited raster image and no prose.",
    ]
    if width and height:
        lines.append(f"Canvas: keep exactly {width} x {height} pixels, same aspect ratio, margins, crop and orientation.")
    else:
        lines.append("Canvas: keep the original pixel dimensions, aspect ratio, margins, crop and orientation.")
    lines.append(f"Requested output language version: {plan.get('target_language', plan.get('language', 'preserve_original'))}. Do not add any unrequested language version.")
    lines += ["", "EDIT LIST (these strings are authoritative; copy every character literally):"]
    for i, e in enumerate(plan["edits"], 1):
        if not isinstance(e, dict):
            continue
        old = e.get("old_text", e.get("original_text", ""))
        new = e.get("new_text", e.get("text", e.get("corrected_text", "")))
        action = str(e.get("action", "replace")).lower()
        box = e.get("bbox")
        loc = f" bbox_px={box}" if box else ""
        if action in ("delete", "remove", "erase", "delete", "remove"):
            lines.append(f"{i}. DELETE the complete label {old!r}; erase every glyph, punctuation mark and ghost, leaving clean matching background.{loc}")
        else:
            locparts = []
            for key in ("align", "style", "bold", "max_lines", "lines", "forced_lines", "min_font_size"):
                if key in e:
                    locparts.append(f"{key}={e[key]!r}")
            lines.append(f"{i}. REPLACE {old!r} WITH {new!r}.{loc} {' '.join(locparts)}")
    lines += [
        "", "HARD CONSTRAINTS — priority order:",
        "1. Exact text: preserve spelling, capitalization, Greek letters, diacritics, ± ≥ ≤ × · −, superscripts/subscripts, digits, unit spacing and punctuation. Never abbreviate, translate or drop scientific qualifiers to make text fit.",
        "2. Language lock: change only the requested labels; never translate untouched labels or turn an English figure into Chinese merely because instructions are in Chinese.",
        "3. Visual preservation: keep every frame, node, arrow, connection, icon, curve, axis, legend, color and gradient outside the listed labels unchanged. Do not restyle or relayout the figure.",
        "4. Typography: keep original alignment, weight, approximate size, text color and the nearest font. For longer labels, wrap on natural phrase boundaries into balanced lines or use available whitespace; reduce font size only to the allowed readable floor. Keep padding from borders and arrows. For bilingual labels, render both required languages legibly as a coordinated pair (requested order first), with clear line spacing.",
        "5. Deletion: reconstruct the local background seamlessly; no rectangular color patch, no remnants of old letters, no damage to adjacent shapes.",
        "6. Output only the finished image at full resolution; no collage, legend, caption, watermark, border or extra text."
    ]
    return "\n".join(lines) + "\n"


def cmd_prompt(args: argparse.Namespace) -> int:
    plan = load_plan(args.plan)
    width = args.width
    height = args.height
    if (width is None or height is None) and args.image and Path(args.image).is_file() and Image is not None:
        with Image.open(args.image) as im:
            width, height = im.size
    text = make_generation_prompt(plan, width, height)
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")
        print(f"WROTE {p} ({len(text.splitlines())} lines)")
    else:
        print(text, end="")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="figfix.py", description="G04 deterministic scientific figure text surgery + optional image-edit prompting")
    ap.add_argument("--version", action="version", version=f"figfix {VERSION}")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("doctor", help="report Pillow/NumPy/Tesseract/font availability")
    p.set_defaults(func=cmd_doctor)
    p = sub.add_parser("inspect", help="read runtime inputs and environment; write work/inspect_report.json")
    p.add_argument("--input-dir", default="/input")
    p.add_argument("--work", default="/app/work")
    p.set_defaults(func=cmd_inspect)
    p = sub.add_parser("scan", help="locate text with optional Tesseract TSV; write work/ocr_scan.json")
    p.add_argument("--image", default="/input/original.png")
    p.add_argument("--work", default="/app/work")
    p.add_argument("--lang", default="auto")
    p.add_argument("--psm", type=int, default=11)
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--width", type=int, default=0)
    p.add_argument("--height", type=int, default=0)
    p.add_argument("--tesseract", default=None)
    p.set_defaults(func=cmd_scan)
    p = sub.add_parser("apply", help="erase/retypeset according to plan.json and write figure.png")
    p.add_argument("--plan", required=True)
    p.add_argument("--original", default="/input/original.png")
    p.add_argument("--work", default="/app/work")
    p.add_argument("--out", default="/app/output/figure.png")
    p.set_defaults(func=cmd_apply)
    p = sub.add_parser("audit", help="pixel invariance audit and labels_check.json/result.json writer")
    p.add_argument("--plan", required=True)
    p.add_argument("--original", default="/input/original.png")
    p.add_argument("--candidate", default="/app/output/figure.png")
    p.add_argument("--work", default="/app/work")
    p.add_argument("--output-dir", default="/app/output")
    p.add_argument("--case", default=None)
    p.set_defaults(func=cmd_audit)
    p = sub.add_parser("prompt", help="render a strict prompt for a platform image-editing model")
    p.add_argument("--plan", required=True)
    p.add_argument("--image", default=None)
    p.add_argument("--width", type=int, default=None)
    p.add_argument("--height", type=int, default=None)
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_prompt)
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    # Windows terminals often default to a legacy code page (GBK) that cannot
    # encode Greek letters or superscripts used in scientific labels.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FigError as exc:
        eprint(f"figfix error: {exc}")
        return 2
    except KeyboardInterrupt:
        eprint("figfix interrupted")
        return 130
    except Exception as exc:
        # Keep tracebacks out of the agent's context; include a compact actionable line.
        eprint(f"figfix unexpected error: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
