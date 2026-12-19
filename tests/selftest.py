#!/usr/bin/env python3
"""Offline, text-only validation suite for the G04 figfix Skill.

The suite builds synthetic scientific figures in a temporary directory (so no
binary fixture is ever shipped), runs the real CLI end to end, and checks:
  * English typo surgery (R01 pattern) without touching a look-alike;
  * confirmed EN->ZH glossary labels on an algorithm flowchart (R02 pattern);
  * Greek letters, superscript and unit correction (R03 pattern);
  * balanced long-title wrapping + complete annotation deletion (R04 pattern);
  * a Chinese/English bilingual stack and an EN target from Chinese input;
  * negative pixel-tamper, overflow, and language-lock cases;
  * prompt generation and package hygiene (text-only, limits, no credentials).

Only Pillow + NumPy are required.  It uses the same interpreter that launches it.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
from PIL import Image, ImageDraw, ImageFont
import numpy as np

SKILL_ROOT = Path(__file__).resolve().parent.parent
FIGFIX = SKILL_ROOT / "scripts" / "figfix.py"
spec = importlib.util.spec_from_file_location("figfix", FIGFIX)
assert spec and spec.loader
figfix = importlib.util.module_from_spec(spec)
sys.modules["figfix"] = figfix
spec.loader.exec_module(figfix)


def run_cli(*args: str, check: bool = False) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run([sys.executable, str(FIGFIX), *map(str, args)], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120)
    if check and proc.returncode != 0:
        raise AssertionError(f"figfix {' '.join(args)} rc={proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return proc


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")


class Fixtures:
    def __init__(self, root: Path):
        self.root = root
        self.atlas = figfix.FontAtlas()
        self.sans = self.atlas.choose("sans", "latin", False)
        self.sans_b = self.atlas.choose("sans", "latin", True)
        self.cjk = self.atlas.choose("sans", "cjk", False)
        self.cjk_b = self.atlas.choose("sans", "cjk", True)

    def face(self, path: Path, size: int):
        return self.atlas.face(path, size)

    def textbox(self, draw: ImageDraw.ImageDraw, xy, text: str, font, anchor="mm", pad=1):
        box = draw.textbbox((int(xy[0]), int(xy[1])), text, font=font, anchor=anchor)
        return [int(box[0] - pad), int(box[1] - pad), int(box[2] + pad), int(box[3] + pad)]

    @staticmethod
    def arrow(draw: ImageDraw.ImageDraw, a, b, color, width=6):
        import math
        draw.line([a, b], fill=color, width=width)
        ang = math.atan2(b[1] - a[1], b[0] - a[0])
        head = 17
        pts = [b, (b[0] - head * math.cos(ang - 0.45), b[1] - head * math.sin(ang - 0.45)), (b[0] - head * math.cos(ang + 0.45), b[1] - head * math.sin(ang + 0.45))]
        draw.polygon(pts, fill=color)

    def label(self, draw, xy, text, face, fill, anchor="mm", pad=1):
        draw.text((int(xy[0]), int(xy[1])), text, font=face, fill=fill, anchor=anchor)
        box = draw.textbbox((int(xy[0]), int(xy[1])), text, font=face, anchor=anchor)
        return [int(box[0] - pad), int(box[1] - pad), int(box[2] + pad), int(box[3] + pad)]

    def r01(self, case_dir: Path):
        W, H = 1500, 860
        bg = (248, 250, 252)
        im = Image.new("RGB", (W, H), bg)
        d = ImageDraw.Draw(im)
        navy, ink, teal, orange, red = (17, 45, 78), (15, 23, 42), (13, 148, 136), (234, 88, 12), (185, 28, 28)
        d.rounded_rectangle([48, 160, 456, 790], radius=26, fill=(224, 242, 254), outline=(56, 189, 248), width=4)
        d.rounded_rectangle([528, 160, 972, 790], radius=26, fill=(240, 253, 250), outline=(45, 212, 191), width=4)
        d.rounded_rectangle([1044, 160, 1452, 790], radius=26, fill=(255, 247, 237), outline=(251, 146, 60), width=4)
        title_box = self.label(d, (750, 66), "Rheumatoid Arthritis: Synovial Inflammation", self.face(self.sans_b, 42), navy)
        d.line([(90, 128), (1410, 128)], fill=(148, 163, 184), width=3)
        # Cell / tissue icons: simple original vector-like shapes, never to be edited.
        d.ellipse([120, 230, 280, 390], fill=(251, 191, 36), outline=(146, 64, 14), width=5)
        d.ellipse([210, 286, 318, 394], fill=(252, 211, 77), outline=(146, 64, 14), width=4)
        d.ellipse([218, 306, 246, 334], fill=(120, 53, 15))
        self.label(d, (288, 575), "Synoviocyte", self.face(self.sans_b, 34), ink)
        self.label(d, (288, 636), "TNF-α  /  IL-6", self.face(self.sans, 31), (51, 65, 85))
        self.label(d, (288, 704), "NF-κB pathway", self.face(self.sans, 31), (51, 65, 85))
        # Target: wrong plural MAPs inside a small orange pill. Look-alikes MAPKs and MMPs remain.
        d.rounded_rectangle([590, 235, 910, 355], radius=30, fill=(255, 237, 213), outline=(249, 115, 22), width=4)
        target = self.label(d, (750, 294), "MAPs", self.face(self.sans_b, 46), red)
        self.label(d, (750, 445), "MAPKs", self.face(self.sans_b, 34), (124, 45, 18))
        self.label(d, (750, 535), "p38 / JNK / ERK", self.face(self.sans, 31), (51, 65, 85))
        self.label(d, (750, 630), "MMPs", self.face(self.sans_b, 38), teal)
        self.label(d, (750, 710), "ECM degradation", self.face(self.sans, 29), (51, 65, 85))
        self.label(d, (1248, 278), "Joint damage", self.face(self.sans_b, 36), orange)
        self.label(d, (1248, 362), "Cartilage loss", self.face(self.sans, 31), (124, 45, 18))
        d.ellipse([1110, 480, 1224, 594], fill=(254, 202, 202), outline=(220, 38, 38), width=5)
        d.line([(1132, 510), (1202, 563)], fill=(185, 28, 28), width=5)
        d.line([(1202, 510), (1132, 563)], fill=(185, 28, 28), width=5)
        self.label(d, (1264, 660), "Bone erosion", self.face(self.sans_b, 32), (153, 27, 27))
        self.arrow(d, (338, 285), (570, 295), (71, 85, 105), 7)
        self.arrow(d, (910, 294), (982, 294), (71, 85, 105), 7)
        self.arrow(d, (960, 294), (1020, 294), (71, 85, 105), 7)
        self.arrow(d, (930, 330), (1080, 470), (13, 148, 136), 6)
        self.arrow(d, (750, 355), (750, 404), (234, 88, 12), 6)
        self.arrow(d, (750, 570), (750, 600), (13, 148, 136), 6)
        self.arrow(d, (972, 632), (1100, 615), (13, 148, 136), 6)
        im.save(case_dir / "original.png")
        task = (
            "# G04-R01｜RA 图 MAPs→MMPs 定点修正\n\n"
            "这是一张关于类风湿关节炎滑膜炎症的英文机制图。请只修正中央橙色信号节点中的缩写：`MAPs` → `MMPs`。\n\n"
            "- 输出语言：保持英文（EN），不要翻译图中任何标签。\n"
            "- 必须保持：`MAPKs` 与已经正确的 `MMPs` 不变；细胞、箭头、配色、框、标题和其他文字全部保留。\n"
            "- 字体：与原标签一致的无衬线粗体；居中替换。\n"
            "- 标签核对：记录 original_text、corrected_text、bbox、font、size_px、verified。\n"
        )
        (case_dir / "task.md").write_text(task, encoding="utf-8")
        save_json(case_dir / "capability_scope.json", {"target_language": "en", "allow_translation": False, "allowed_edits": ["MAPs -> MMPs"], "must_preserve": ["MAPKs", "MMPs", "all non-target graphics"]})
        save_json(case_dir / "font_rules.json", {"target_language": "en", "latin_font": "sans-serif", "weight": "bold", "keep_original_size": True})
        save_json(case_dir / "case.json", {"case_id": "G04-R01", "title": "RA 图 MAPs→MMPs 定点修正", "output_contract": {"figure": {"type": "path", "required": True, "value": "figure.png"}, "labels_check": {"type": "path", "required": True, "value": "labels_check.json"}}, "output_root": str(case_dir / "out")})
        plan = {"case_id": "G04-R01", "target_language": "en", "untouched": [{"text": "MAPKs", "reason": "different kinase abbreviation, explicitly preserved"}, {"text": "MMPs", "reason": "already correct"}], "edits": [{"id": "E01", "action": "replace", "old_text": "MAPs", "new_text": "MMPs", "bbox": target, "style": "sans", "bold": True, "font_size": 46, "color": "#B91C1C", "align": "center"}]}
        save_json(case_dir / "plan.json", plan)
        return target

    def r02(self, case_dir: Path, bilingual: bool = False):
        W, H = 1520, 960
        im = Image.new("RGB", (W, H), (241, 245, 249))
        d = ImageDraw.Draw(im)
        ink = (15, 23, 42)
        titlebox = self.label(d, (760, 62), "Machine Learning Pipeline" if not bilingual else "Data Processing Pipeline", self.face(self.sans_b, 42), (30, 58, 138))
        items = [
            ("Input Data", (190, 240, 520, 370), (219, 234, 254), (59, 130, 246), "输入数据"),
            ("Preprocessing", (660, 240, 1030, 370), (220, 252, 231), (34, 197, 94), "数据预处理"),
            ("Feature Extraction", (1060, 240, 1430, 390), (254, 249, 195), (234, 179, 8), "特征提取"),
            ("Model Training", (430, 650, 880, 790), (243, 232, 255), (168, 85, 247), "模型训练"),
            ("Output", (980, 650, 1320, 790), (255, 228, 230), (244, 63, 94), "输出结果"),
        ]
        boxes = {}
        for i, (en, rect, fill, outline, zh) in enumerate(items):
            d.rounded_rectangle(rect, radius=26, fill=fill, outline=outline, width=5)
            cx, cy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
            boxes[i] = self.label(d, (cx, cy), en, self.face(self.sans_b, 34), ink)
        self.arrow(d, (520, 305), (640, 305), (71, 85, 105), 7)
        self.arrow(d, (1030, 305), (1042, 305), (71, 85, 105), 7)
        self.arrow(d, (1245, 390), (820, 480), (71, 85, 105), 7)
        self.arrow(d, (820, 480), (685, 630), (71, 85, 105), 7)
        self.arrow(d, (880, 720), (960, 720), (71, 85, 105), 7)
        # A decorative decision diamond and unchanged symbol remain bit-exact.
        d.polygon([(760, 485), (825, 545), (760, 605), (695, 545)], fill=(224, 231, 255), outline=(99, 102, 241), width=5)
        self.label(d, (760, 545), "OK?", self.face(self.sans, 28), (55, 48, 163))
        im.save(case_dir / "original.png")
        terms = {"source_language": "en", "target_language": "zh", "terms": [{"en": x[0], "zh": x[4], "source": "confirmed_glossary"} for x in items]}
        save_json(case_dir / "terms.json", terms)
        if bilingual:
            task = "# G04-R02B｜算法流程图双语标签自备变体\n\n把以下五个节点的标签改为「英文在上、中文在下」的中英双语版本，其他内容保持原样。术语仅用 terms.json 中已确认写法。\n"
            save_json(case_dir / "capability_scope.json", {"target_language": "bilingual", "language_pair": ["en", "zh"], "stack_order": ["en", "zh"], "source_terms_only": True})
            case_id = "G04-R02B"
        else:
            task = "# G04-R02｜算法流程图按确认词表转中文\n\n请根据 terms.json 将图中五个算法节点的标签全部改成中文；仅输出中文版本，不保留英文原文（公式/缩写/符号除外）。其他图形、箭头、标题、配色保持原样。\n"
            save_json(case_dir / "capability_scope.json", {"target_language": "zh", "source_language": "en", "translation_scope": "all labels listed in terms.json", "use_confirmed_terms_only": True, "preserve_latin_symbols": True})
            case_id = "G04-R02"
        (case_dir / "task.md").write_text(task, encoding="utf-8")
        save_json(case_dir / "font_rules.json", {"target_language": "bilingual" if bilingual else "zh", "cjk_font": "sans-serif", "latin_font": "sans-serif", "prefer_uniform_node_size": True})
        save_json(case_dir / "case.json", {"case_id": case_id, "title": "算法流程图按确认词表转中文" if not bilingual else "双语变体", "output_contract": {"figure": {"type": "path", "required": True, "value": "figure.png"}, "labels_check": {"type": "path", "required": True, "value": "labels_check.json"}}, "output_root": str(case_dir / "out")})
        edits = []
        for i, (en, rect, fill, outline, zh) in enumerate(items):
            if bilingual:
                # English first, Chinese second, as explicitly required by this self-made variant.
                new = en + "\n" + zh
                maxlines = 2
            else:
                new = zh
                maxlines = 1
            edits.append({"id": f"L{i + 1:02d}", "action": "replace", "old_text": en, "new_text": new, "bbox": boxes[i], "style": "sans", "bold": True, "font_size": 34 if not bilingual else 29, "line_gap_ratio": 0.18, "max_lines": maxlines, "align": "center", "term_source": "terms.json#/terms/" + str(i), "needs_confirmation": False})
        plan = {"case_id": case_id, "target_language": "bilingual" if bilingual else "zh", "edits": edits, "untouched": [{"text": "OK?", "reason": "not in terms.json; not a requested node label"}]}
        save_json(case_dir / "plan.json", plan)
        return boxes

    def r03(self, case_dir: Path):
        W, H = 1720, 690
        im = Image.new("RGB", (W, H), (255, 255, 255))
        d = ImageDraw.Draw(im)
        colors = [(239, 246, 255), (240, 253, 244), (254, 242, 242)]
        outlines = [(59, 130, 246), (22, 163, 74), (220, 38, 38)]
        rects = [(70, 220, 520, 455), (640, 220, 1130, 455), (1245, 220, 1650, 455)]
        titlebox = self.label(d, (860, 72), "TGF-β/Smad signaling and matrix remodeling", self.face(self.sans_b, 41), (30, 41, 59))
        for r, f, o in zip(rects, colors, outlines):
            d.rounded_rectangle(r, radius=24, fill=f, outline=o, width=5)
        b1 = self.label(d, (295, 280), "TGF-β receptor", self.face(self.sans_b, 34), (30, 64, 175))
        self.label(d, (295, 355), "phosphorylation", self.face(self.sans, 29), (51, 65, 85))
        # Deliberately wrong Greek letter beta instead of alpha on the marker label.
        bad1 = self.label(d, (295, 414), "β-SMA", self.face(self.sans_b, 43), (30, 64, 175))
        self.label(d, (885, 275), "Goodness of fit", self.face(self.sans_b, 34), (21, 128, 61))
        bad2 = self.label(d, (885, 355), "R2 ≥ 0.95", self.face(self.sans_b, 44), (21, 128, 61))
        self.label(d, (885, 415), "n = 6 biological replicates", self.face(self.sans, 27), (51, 65, 85))
        self.label(d, (1448, 280), "Particle diameter", self.face(self.sans_b, 34), (153, 27, 27))
        bad3 = self.label(d, (1448, 355), "10 um", self.face(self.sans_b, 44), (153, 27, 27))
        self.label(d, (1448, 415), "mean ± s.d.", self.face(self.sans, 28), (51, 65, 85))
        self.arrow(d, (520, 338), (620, 338), (71, 85, 105), 7)
        self.arrow(d, (1130, 338), (1225, 338), (71, 85, 105), 7)
        self.label(d, (580, 510), "Legend: blue = receptor; red = particle", self.face(self.sans, 27), (71, 85, 105))
        im.save(case_dir / "original.png")
        (case_dir / "task.md").write_text(
            "# G04-R03｜横版流程图三处文字与公式修正\n\n英文图稿保持英文，不做翻译。请精确修正以下三处（其余文字和图形一律保留）：\n"
            "1. 第一框下排：`β-SMA` 改为 `α-SMA`（α 是希腊字母 alpha）。\n"
            "2. 第二框统计量：`R2 ≥ 0.95` 改为 `R² ≥ 0.95`（2 必须是上标）。\n"
            "3. 第三框粒径：`10 um` 改为 `10 μm`（μ 是希腊字母 mu，微米）。\n",
            encoding="utf-8",
        )
        save_json(case_dir / "capability_scope.json", {"target_language": "en", "allow_translation": False, "scope": ["three formula/unit corrections only"], "preserve_symbols": ["β", "±", "≥"]})
        save_json(case_dir / "font_rules.json", {"target_language": "en", "latin_font": "sans-serif", "weight": "bold", "formula_symbols": "must render as real Greek/superscript glyphs", "no_plain_text_fallback": True})
        save_json(case_dir / "case.json", {"case_id": "G04-R03", "title": "横版流程图三处文字与公式修正", "output_contract": {"figure": {"type": "path", "required": True, "value": "figure.png"}, "labels_check": {"type": "path", "required": True, "value": "labels_check.json"}}, "output_root": str(case_dir / "out")})
        edits = [
            {"id": "F01", "action": "replace", "old_text": "β-SMA", "new_text": "α-SMA", "bbox": bad1, "style": "sans", "bold": True, "font_size": 43, "align": "center"},
            {"id": "F02", "action": "replace", "old_text": "R2 ≥ 0.95", "new_text": "R² ≥ 0.95", "bbox": bad2, "style": "sans", "bold": True, "font_size": 44, "align": "center"},
            {"id": "F03", "action": "replace", "old_text": "10 um", "new_text": "10 μm", "bbox": bad3, "style": "sans", "bold": True, "font_size": 44, "align": "center"},
        ]
        save_json(case_dir / "plan.json", {"case_id": "G04-R03", "target_language": "en", "edits": edits, "untouched": [{"text": "TGF-β/Smad signaling and matrix remodeling", "reason": "title already correct; β preserved"}, {"text": "mean ± s.d.", "reason": "statistical notation unchanged"}]})
        return [bad1, bad2, bad3]

    def r04(self, case_dir: Path, chinese_variant: bool = False):
        if chinese_variant:
            W, H = 1480, 820
            im = Image.new("RGB", (W, H), (255, 251, 235))
            d = ImageDraw.Draw(im)
            band = (254, 243, 199)
            d.rounded_rectangle([80, 42, 1400, 218], radius=22, fill=band, outline=(217, 119, 6), width=4)
            old = "研究技术路线"
            new = "面向转化医学的单细胞与空间多组学整合研究技术路线图"
            tface = self.face(self.cjk_b, 45)
            title_box = self.label(d, (740, 130), old, tface, (120, 53, 15))
            d.line([(130, 218), (130, 700), (1350, 700)], fill=(180, 83, 9), width=5)
            for i, (cx, txt) in enumerate([(280, "样本采集"), (620, "多组学检测"), (960, "整合分析"), (1240, "临床转化")]):
                d.rounded_rectangle([cx - 130, 360, cx + 130, 485], radius=22, fill=(255, 255, 255), outline=(217, 119, 6), width=4)
                self.label(d, (cx, 423), txt, self.face(self.cjk, 32), (120, 53, 15))
                if i < 3:
                    self.arrow(d, (cx + 130, 423), (cx + 192, 423), (180, 83, 9), 5)
            im.save(case_dir / "original.png")
            (case_dir / "task.md").write_text("# G04-R04Z｜中文长标题排版自备变体\n\n只把顶部短标题替换为完整长标题，一个字都不要删；允许居中折成两行并在可读范围内缩小字号。其余路线、阶段框和箭头保持不变。\n", encoding="utf-8")
            save_json(case_dir / "case.json", {"case_id": "G04-R04Z", "output_contract": {"figure": {"type": "path", "required": True, "value": "figure.png"}, "labels_check": {"type": "path", "required": True, "value": "labels_check.json"}}, "output_root": str(case_dir / "out")})
            save_json(case_dir / "capability_scope.json", {"target_language": "zh", "preserve_qualifiers": True, "allow_wrap": True, "max_lines": 2})
            save_json(case_dir / "font_rules.json", {"target_language": "zh", "cjk_font": "sans-serif", "weight": "bold", "min_readable_px": 24})
            plan = {"case_id": "G04-R04Z", "target_language": "zh", "edits": [{"id": "T01", "action": "replace", "old_text": old, "new_text": new, "bbox": title_box, "style": "sans", "bold": True, "font_size": 45, "min_font_size": 24, "max_lines": 2, "max_width": 900, "align": "center", "color": "#78350F"}]}
            save_json(case_dir / "plan.json", plan)
            return [title_box]

        W, H = 1600, 900
        im = Image.new("RGB", (W, H), (248, 250, 252))
        d = ImageDraw.Draw(im)
        navy, teal, amber, ink = (30, 58, 138), (13, 148, 136), (217, 119, 6), (30, 41, 59)
        # Header band has ample interior whitespace; the new title must wrap, not leak out.
        d.rounded_rectangle([70, 36, 1530, 205], radius=24, fill=(219, 234, 254), outline=(59, 130, 246), width=4)
        oldtitle = "Research Roadmap"
        newtitle = "Integrating Single-Cell and Spatial Multi-Omics for Translational Discovery"
        title_box = self.label(d, (800, 120), oldtitle, self.face(self.sans_b, 45), navy)
        # Four roadmap stages with original icons and arrows.
        stages = [(235, "Discovery", (219, 234, 254), (37, 99, 235)), (615, "Validation", (204, 251, 241), (13, 148, 136)), (995, "Translation", (254, 243, 199), (217, 119, 6)), (1375, "Impact", (224, 231, 255), (79, 70, 229))]
        for i, (cx, txt, fill, outline) in enumerate(stages):
            d.rounded_rectangle([cx - 150, 335, cx + 150, 485], radius=22, fill=fill, outline=outline, width=5)
            d.ellipse([cx - 26, 352, cx + 26, 404], fill=outline)
            self.label(d, (cx, 447), txt, self.face(self.sans_b, 30), ink)
            if i < 3:
                self.arrow(d, (cx + 152, 410), (cx + 228, 410), (71, 85, 105), 7)
        d.rounded_rectangle([230, 600, 1370, 782], radius=26, fill=(255, 247, 237), outline=(251, 146, 60), width=4)
        # A colored status dot is an icon, not part of the text. Deletion must leave it untouched.
        d.ellipse([292, 666, 346, 720], fill=(220, 38, 38), outline=(127, 29, 29), width=4)
        deletion_box = self.label(d, (865, 690), "Threshold T ≥ 30 °C (exclude)", self.face(self.sans, 36), (124, 45, 18))
        self.label(d, (866, 748), "Quality control gate", self.face(self.sans, 26), (154, 52, 18))
        d.line([(370, 692), (410, 692)], fill=(180, 83, 9), width=5)
        im.save(case_dir / "original.png")
        (case_dir / "task.md").write_text(
            "# G04-R04｜技术路线长标题与阈值删除\n\n保持英文版本，不翻译。\n"
            "1. 顶部标题 `Research Roadmap` 替换为完整长标题 `Integrating Single-Cell and Spatial Multi-Omics for Translational Discovery`；不得删除任何限定词。可居中折为两行并在可读范围内调整字号，不能溢出标题带或压住下方阶段。\n"
            "2. 删除底部橙色框内的注释 `Threshold T ≥ 30 °C (exclude)`，无痕清除全部旧字；保留橙框、红色图标和其下方的 `Quality control gate`。\n"
            "3. 四个阶段框、图标、箭头与配色均保持原样。\n",
            encoding="utf-8",
        )
        save_json(case_dir / "capability_scope.json", {"target_language": "en", "allowed_edits": ["replace title", "delete threshold annotation"], "preserve_qualifiers": True, "allow_wrap": True, "max_lines": 2, "must_preserve": ["all stage boxes", "red status icon", "Quality control gate"]})
        save_json(case_dir / "font_rules.json", {"target_language": "en", "title_font": "sans-serif bold", "body_font": "sans-serif regular", "title_align": "center", "min_title_px": 24})
        save_json(case_dir / "case.json", {"case_id": "G04-R04", "title": "技术路线长标题与阈值删除", "output_contract": {"figure": {"type": "path", "required": True, "value": "figure.png"}, "labels_check": {"type": "path", "required": True, "value": "labels_check.json"}}, "output_root": str(case_dir / "out")})
        plan = {"case_id": "G04-R04", "target_language": "en", "untouched": [{"text": "Quality control gate", "reason": "label below deletion target must remain"}, {"text": "red status icon", "reason": "non-text graphic"}], "edits": [
            {"id": "T01", "action": "replace", "old_text": oldtitle, "new_text": newtitle, "bbox": title_box, "style": "sans", "bold": True, "font_size": 45, "min_font_size": 24, "max_lines": 2, "align": "center", "color": "#1E3A8A"},
            {"id": "D01", "action": "delete", "old_text": "Threshold T ≥ 30 °C (exclude)", "new_text": "", "bbox": deletion_box},
        ]}
        save_json(case_dir / "plan.json", plan)
        return title_box, deletion_box

    def zh_to_en(self, case_dir: Path):
        W, H = 1180, 520
        im = Image.new("RGB", (W, H), (245, 243, 255))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([110, 150, 1070, 360], radius=30, fill=(237, 233, 254), outline=(124, 58, 237), width=5)
        old = "输入数据"
        new = "Input Data"
        box = self.label(d, (590, 255), old, self.face(self.cjk_b, 48), (76, 29, 149))
        im.save(case_dir / "original.png")
        (case_dir / "task.md").write_text("# G04-Bilingual reverse check\n\n将中文标签 `输入数据` 改为英文 `Input Data`；保留所有图形和颜色，不添加多余语言。\n", encoding="utf-8")
        save_json(case_dir / "case.json", {"case_id": "G04-LANG-EN", "output_contract": {"figure": {"type": "path", "required": True, "value": "figure.png"}, "labels_check": {"type": "path", "required": True, "value": "labels_check.json"}}, "output_root": str(case_dir / "out")})
        save_json(case_dir / "plan.json", {"case_id": "G04-LANG-EN", "target_language": "en", "edits": [{"id": "E01", "action": "replace", "old_text": old, "new_text": new, "bbox": box, "style": "sans", "bold": True, "font_size": 48, "align": "center", "color": "#4C1D95"}]})
        return box


def load(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


class FigureSkillTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        # Use a disposable directory under the caller's workspace.  Some Windows
        # service sandboxes provide a private TEMP directory without child-create rights.
        cls.tmp = Path.cwd() / f".figfix_selftest_{os.getpid()}"
        cls.tmp.mkdir(parents=False, exist_ok=False)
        cls.fx = Fixtures(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def prepare(self, name: str, maker, *args):
        case = self.tmp / name
        case.mkdir()
        maker(case, *args)
        work = case / "work"
        out = case / "out"
        return case, work, out

    def run_ok(self, case: Path, work: Path, out: Path, expect_rc: int = 0):
        r = run_cli("inspect", "--input-dir", case, "--work", work)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        r = run_cli("apply", "--plan", case / "plan.json", "--original", case / "original.png", "--work", work, "--out", out / "figure.png")
        self.assertEqual(r.returncode, expect_rc, r.stderr + r.stdout)
        r2 = run_cli("audit", "--plan", case / "plan.json", "--original", case / "original.png", "--candidate", out / "figure.png", "--work", work, "--output-dir", out, "--case", case / "case.json")
        return r, r2

    def test_01_r01_typo_precision_and_lookalike(self):
        case, work, out = self.prepare("r01", self.fx.r01)
        self.assertEqual(case.name, "r01")
        original_before = (case / "original.png").read_bytes()
        r, a = self.run_ok(case, work, out)
        self.assertEqual(a.returncode, 0, r.stdout + a.stdout + a.stderr)
        self.assertEqual((case / "original.png").read_bytes(), original_before, "original must never be overwritten")
        orig = np.array(Image.open(case / "original.png").convert("RGB"))
        cand = np.array(Image.open(out / "figure.png").convert("RGB"))
        self.assertEqual(orig.shape, cand.shape)
        rec = load(work / "render_record.json")
        allowed = np.zeros(orig.shape[:2], dtype=bool)
        for e in rec["edits"]:
            for key in ("erase_box", "measured_bbox"):
                x0, y0, x1, y1 = e[key]
                allowed[y0:y1, x0:x1] = True
        diff = np.any(orig != cand, axis=2)
        self.assertEqual(int(np.count_nonzero(diff & ~allowed)), 0)
        self.assertGreater(int(np.count_nonzero(diff)), 100)
        lc = load(out / "labels_check.json")
        self.assertEqual(lc["case_id"], "G04-R01")
        self.assertTrue(lc["all_verified"])
        self.assertEqual(lc["target_language"], "en")
        self.assertEqual(lc["labels"][0]["corrected_text"], "MMPs")
        self.assertEqual(lc["labels"][0]["original_text"], "MAPs")
        self.assertTrue(lc["labels"][0]["verified"])
        self.assertIn("Arial", lc["labels"][0]["font"])
        res = load(out / "result.json")
        self.assertEqual(res["case_id"], "G04-R01")
        self.assertEqual(res["figure"], "figure.png")
        self.assertEqual(res["labels_check"], "labels_check.json")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["pixel_invariance"]["changed_pixels_outside_allowed"], 0)
        # untouched look-alikes' rectangular cores literally unchanged
        self.assertTrue(np.array_equal(orig[425:470, 680:830], cand[425:470, 680:830]))
        self.assertTrue(np.array_equal(orig[605:660, 690:820], cand[605:660, 690:820]))

    def test_02_r02_confirmed_glossary_chinese_only(self):
        case, work, out = self.prepare("r02", self.fx.r02, False)
        r, a = self.run_ok(case, work, out)
        self.assertEqual(a.returncode, 0, r.stdout + a.stdout + a.stderr)
        lc = load(out / "labels_check.json")
        expected = ["输入数据", "数据预处理", "特征提取", "模型训练", "输出结果"]
        self.assertEqual([x["corrected_text"] for x in lc["labels"]], expected)
        self.assertTrue(all(x["verified"] for x in lc["labels"]))
        self.assertTrue(all(x["font_files"] for x in lc["labels"]))
        self.assertTrue(any("msyh" in f.lower() or "noto" in f.lower() for f in lc["labels"][0]["font_files"]))
        self.assertTrue(lc["all_verified"])
        res = load(out / "result.json")
        self.assertEqual(res["case_id"], "G04-R02")
        self.assertEqual(res["pixel_invariance"]["changed_pixels_outside_allowed"], 0)
        # text colors were sampled from the original dark ink, not replaced with a default hue
        self.assertEqual(lc["labels"][0]["text_color"], "#0F172A")

    def test_03_r02_bilingual_stack(self):
        case, work, out = self.prepare("r02b", self.fx.r02, True)
        r, a = self.run_ok(case, work, out)
        self.assertEqual(a.returncode, 0, r.stdout + a.stdout + a.stderr)
        lc = load(out / "labels_check.json")
        self.assertEqual(lc["target_language"], "bilingual")
        self.assertTrue(lc["all_verified"])
        for entry in lc["labels"]:
            self.assertEqual(len(entry["lines"]), 2)
            self.assertIn("\n", entry["corrected_text"])
            self.assertGreaterEqual(entry["line_gap_px"], 3)
            self.assertEqual(entry["language"], "bilingual")
            joined_files = " ".join(entry["font_files"]).lower()
            self.assertTrue(any(k in joined_files for k in ("arial", "liberation", "dejavusans")), entry["font_files"])
            self.assertTrue(any(k in joined_files for k in ("msyh", "noto", "sourcehan", "deng", "simsun", "simhei")), entry["font_files"])
        fig = np.array(Image.open(out / "figure.png").convert("RGB"))
        self.assertEqual(fig.shape, (960, 1520, 3))

    def test_04_r03_formulas_symbols_units(self):
        case, work, out = self.prepare("r03", self.fx.r03)
        r, a = self.run_ok(case, work, out)
        self.assertEqual(a.returncode, 0, r.stdout + a.stdout + a.stderr)
        lc = load(out / "labels_check.json")
        got = [x["corrected_text"] for x in lc["labels"]]
        self.assertEqual(got, ["α-SMA", "R² ≥ 0.95", "10 μm"])
        self.assertTrue(lc["all_verified"])
        for x in lc["labels"]:
            self.assertEqual(x["target_language"], "en")
            self.assertFalse(x["overflowed"])
            self.assertEqual(x["line_count"], 1)
            self.assertTrue(x["font_files"])
        res = load(out / "result.json")
        self.assertEqual(res["pixel_invariance"]["changed_pixels_outside_allowed"], 0)

    def test_05_r04_long_title_wrap_and_clean_delete(self):
        case, work, out = self.prepare("r04", self.fx.r04, False)
        r, a = self.run_ok(case, work, out)
        self.assertEqual(a.returncode, 0, r.stdout + a.stdout + a.stderr)
        lc = load(out / "labels_check.json")
        title, deletion = lc["labels"]
        self.assertEqual(title["action"], "replace")
        self.assertEqual(figfix.normalized_text("".join(title["lines"])), figfix.normalized_text("Integrating Single-Cell and Spatial Multi-Omics for Translational Discovery"))
        self.assertEqual(title["line_count"], 2)
        self.assertFalse(title["overflowed"])
        self.assertGreaterEqual(title["size_px"], 24)
        self.assertLessEqual(title["size_px"], 45)
        x0, y0, x1, y1 = title["new_bbox"]
        # Inside the original blue header interior, not crossing its outline.
        self.assertGreater(x0, 70)
        self.assertLess(x1, 1530)
        self.assertGreater(y0, 36)
        self.assertLess(y1, 205)
        self.assertEqual(deletion["action"], "delete")
        self.assertTrue(deletion["erased"])
        self.assertTrue(deletion["verified"])
        self.assertIsNone(deletion["new_bbox"])
        self.assertEqual(lc["verified_count"], 2)
        self.assertTrue(lc["all_verified"])
        orig = np.array(Image.open(case / "original.png").convert("RGB"))
        cand = np.array(Image.open(out / "figure.png").convert("RGB"))
        dx0, dy0, dx1, dy1 = deletion["erase_box"]
        # The entire old annotation is replaced by the sampled amber fill: no ghost glyphs.
        self.assertTrue(np.all(cand[dy0:dy1, dx0:dx1] == np.array([255, 247, 237], dtype=np.uint8)))
        self.assertGreater(np.count_nonzero(np.any(orig[dy0:dy1, dx0:dx1] != cand[dy0:dy1, dx0:dx1], axis=2)), 500)
        # Neighboring red icon and lower caption are exactly preserved.
        self.assertTrue(np.array_equal(orig[650:735, 280:355], cand[650:735, 280:355]))
        self.assertTrue(np.array_equal(orig[730:770, 500:1200], cand[730:770, 500:1200]))

    def test_06_chinese_long_title_variant(self):
        case, work, out = self.prepare("r04z", self.fx.r04, True)
        r, a = self.run_ok(case, work, out)
        self.assertEqual(a.returncode, 0, r.stdout + a.stdout + a.stderr)
        lc = load(out / "labels_check.json")
        title = lc["labels"][0]
        target = "面向转化医学的单细胞与空间多组学整合研究技术路线图"
        self.assertEqual(figfix.normalized_text("".join(title["lines"])), target)
        self.assertEqual(title["line_count"], 2, title)
        self.assertFalse(any(ln.endswith("空") for ln in title["lines"]), title["lines"])
        self.assertFalse(any(ln.startswith("间") for ln in title["lines"]), title["lines"])
        self.assertGreaterEqual(title["size_px"], 24)
        self.assertLessEqual(title["size_px"], 45)
        self.assertLessEqual(title["new_bbox"][3], 218)
        self.assertTrue(lc["all_verified"])

    def test_07_reverse_en_target(self):
        case, work, out = self.prepare("lang_en", self.fx.zh_to_en)
        r, a = self.run_ok(case, work, out)
        self.assertEqual(a.returncode, 0, r.stdout + a.stdout + a.stderr)
        lc = load(out / "labels_check.json")
        self.assertEqual(lc["labels"][0]["corrected_text"], "Input Data")
        self.assertEqual(lc["target_language"], "en")
        self.assertFalse(figfix.contains_han("".join(lc["labels"][0]["lines"])))
        self.assertTrue(lc["all_verified"])

    def test_07b_scientific_glyph_repertoire_not_tofu(self):
        atlas = figfix.FontAtlas()
        ts = figfix.Typesetter(atlas, "sans", True)
        probes = "θεθαβγδΔΣΩ ≥ ≤ ± × · − ° µ μ → ²³ ₀₁₂₃₄₅₆₇₈₉ ⁻⁶⁺ R² CO₂ H₂O 10⁻⁶ m²·s⁻¹"
        tile = ts.render_line(probes, 44)
        self.assertGreater(tile.width, 400)
        self.assertGreater(tile.height, 20)
        self.assertTrue(tile.font_files)
        # Each non-space character must resolve to a glyph supplied by an installed face.
        for ch in probes:
            if ch.isspace():
                continue
            face, _path = atlas.primary_face(ch, 44, "sans", True, None, None)
            self.assertTrue(atlas.covers(_path, 44, ch), f"reported face does not cover {ch!r} U+{ord(ch):04X}")
        # Palette/index of faces may include fallback glyph fonts for superscripts/subscripts.
        self.assertGreaterEqual(len(tile.font_files), 1)
        italic_tile = figfix.Typesetter(atlas, "serif", False, italic=True).render_line("θ ε R² p < 0.05", 40)
        self.assertGreater(italic_tile.width, 100)
        self.assertTrue(any(k in " ".join(italic_tile.families).lower() for k in ("italic", "oblique")), italic_tile.families)

    def test_07c_cached_ocr_scan_id_resolves_locator(self):
        case, work, out = self.prepare("scanid", self.fx.r01)
        target = load(case / "plan.json")["edits"][0]["bbox"]
        save_json(work / "ocr_scan.json", {"schema": "g04-ocr-scan/v1", "lines": [{"id": "L001", "text": "MAPs", "bbox": target, "word_ids": ["W001"]}], "words": [{"id": "W001", "line_id": "L001", "text": "MAPs", "bbox": target, "conf": 96.0}]})
        plan = load(case / "plan.json")
        del plan["edits"][0]["bbox"]
        plan["edits"][0]["scan_id"] = "W001"
        save_json(case / "plan.json", plan)
        r, a = self.run_ok(case, work, out)
        self.assertEqual(a.returncode, 0, r.stdout + a.stdout + a.stderr)
        self.assertEqual(load(out / "labels_check.json")["labels"][0]["old_bbox"], target)

    def test_08_tamper_outside_allowed_is_detected(self):
        case, work, out = self.prepare("tamper", self.fx.r01)
        r, a = self.run_ok(case, work, out)
        self.assertEqual(a.returncode, 0)
        p = out / "figure.png"
        im = np.array(Image.open(p).convert("RGB"))
        im[830, 1400] = [0, 0, 0]  # far outside the edited orange label
        Image.fromarray(im, "RGB").save(p)
        a2 = run_cli("audit", "--plan", case / "plan.json", "--original", case / "original.png", "--candidate", p, "--work", work, "--output-dir", out, "--case", case / "case.json")
        self.assertEqual(a2.returncode, 2, a2.stdout + a2.stderr)
        lc = load(out / "labels_check.json")
        self.assertFalse(lc["all_verified"])
        self.assertGreaterEqual(lc["pixel_audit"]["changed_pixels_outside_allowed"], 1)
        self.assertFalse(load(out / "result.json")["all_verified"])
        self.assertEqual(load(out / "result.json")["status"], "needs_review")

    def test_09_overflow_is_reported_not_faked(self):
        case = self.tmp / "overflow"
        case.mkdir()
        self.fx.r04(case)
        work, out = case / "work", case / "out"
        plan = load(case / "plan.json")
        plan["edits"] = [plan["edits"][0]]
        plan["edits"][0]["draw_box"] = [500, 95, 640, 150]
        plan["edits"][0]["min_font_size"] = 30
        plan["edits"][0]["max_lines"] = 1
        save_json(case / "plan.json", plan)
        r = run_cli("apply", "--plan", case / "plan.json", "--original", case / "original.png", "--work", work, "--out", out / "figure.png")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        rec = load(work / "render_record.json")
        self.assertFalse(rec["edits"][0]["verified"])
        self.assertTrue(rec["edits"][0]["overflow"])
        a = run_cli("audit", "--plan", case / "plan.json", "--original", case / "original.png", "--candidate", out / "figure.png", "--work", work, "--output-dir", out, "--case", case / "case.json")
        self.assertEqual(a.returncode, 2, a.stdout)
        lc = load(out / "labels_check.json")
        self.assertFalse(lc["all_verified"])
        self.assertFalse(lc["labels"][0]["verified"])
        self.assertTrue(lc["labels"][0]["overflowed"])

    def test_10_language_lock_violation_is_detected(self):
        case = self.tmp / "language"
        case.mkdir()
        self.fx.r01(case)
        work, out = case / "work", case / "out"
        plan = load(case / "plan.json")
        # Simulate a model accidentally translating an English-locked replacement into Chinese.
        plan["edits"][0]["new_text"] = "基质金属蛋白酶"
        plan["edits"][0]["font_size"] = 36
        save_json(case / "plan.json", plan)
        r = run_cli("apply", "--plan", case / "plan.json", "--original", case / "original.png", "--work", work, "--out", out / "figure.png")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        a = run_cli("audit", "--plan", case / "plan.json", "--original", case / "original.png", "--candidate", out / "figure.png", "--work", work, "--output-dir", out, "--case", case / "case.json")
        self.assertEqual(a.returncode, 2, a.stdout + a.stderr)
        res = load(out / "result.json")
        self.assertFalse(res["all_verified"])
        self.assertTrue(any("target_language=en" in w for w in res["warnings"]))
        self.assertFalse(load(out / "labels_check.json")["all_verified"])

    def test_11_prompt_contains_exact_machine_readable_mapping(self):
        case = self.tmp / "prompt"
        case.mkdir()
        self.fx.r04(case)
        prompt_path = case / "work" / "prompt.txt"
        r = run_cli("prompt", "--plan", case / "plan.json", "--image", case / "original.png", "--out", prompt_path)
        self.assertEqual(r.returncode, 0, r.stderr)
        text = prompt_path.read_text(encoding="utf-8")
        self.assertIn("Integrating Single-Cell and Spatial Multi-Omics for Translational Discovery", text)
        self.assertIn("DELETE the complete label 'Threshold T ≥ 30 °C (exclude)'", text)
        self.assertIn("1600 x 900", text)
        self.assertIn("Never abbreviate", text)
        self.assertIn("Do not add any unrequested language version", text)

    def test_12_scan_without_tesseract_is_actionable(self):
        r = run_cli("scan", "--image", self.tmp / "nothing.png", "--work", self.tmp / "ocr")
        # The environment may or may not have tesseract; either actionable error or missing-image error is fine.
        if not shutil.which("tesseract"):
            self.assertIn("tesseract", r.stderr.lower())
        self.assertEqual(r.returncode, 2)

    def test_13_package_hygiene_text_only_and_limits(self):
        excluded_dirs = {"tests", "__pycache__"}
        allowed_ext = {".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv", ".tex", ".py", ".sh", ".js", ".html", ".css", ".svg"}
        total = 0
        files = []
        for root, dirs, names in os.walk(SKILL_ROOT):
            dirs[:] = [d for d in dirs if d not in {"__pycache__", ".git"}]
            for name in names:
                p = Path(root) / name
                rel = p.relative_to(SKILL_ROOT).as_posix()
                # The submission package itself is everything under outputs; tests are included in GitHub source but still text.
                if p.suffix.lower() == ".pyc":
                    self.fail(f"bytecode leaked: {rel}")
                self.assertIn(p.suffix.lower(), allowed_ext, f"non-text artifact in package: {rel}")
                raw = p.read_bytes()
                total += len(raw)
                files.append(p)
                self.assertLessEqual(len(raw), 500 * 1024, rel)
                raw.decode("utf-8")  # valid UTF-8
        self.assertEqual(len(files), len(set(files)))
        self.assertLessEqual(len(files), 50)
        self.assertLessEqual(total, 2 * 1024 * 1024)
        required = ["SKILL.md", "SUBMISSION.md", "GITHUB_URL.txt"]
        for name in required:
            self.assertTrue((SKILL_ROOT / name).is_file(), f"missing root {name}")
        # Static credential hygiene on shipping text (tests intentionally contain no keys either).
        patterns = [r"asp_[A-Za-z0-9]{20,}", r"gh[pousr]_[A-Za-z0-9]{25,}", r"sk-[A-Za-z0-9]{20,}", r"Authorization:\s*Bearer\s+[A-Za-z0-9_.-]{15,}"]
        for p in files:
            txt = p.read_text(encoding="utf-8")
            for pat in patterns:
                self.assertIsNone(__import__("re").search(pat, txt), f"possible credential literal in {p}")
        # YAML front matter: name and description are present and the name is a clean reusable identifier.
        head = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8").split("---", 2)
        self.assertEqual(len(head), 3)
        self.assertRegex(head[1], r"(?m)^name:\s*[a-z][a-z0-9-]{2,63}\s*$")
        self.assertRegex(head[1], r"(?ms)^description:\s*.+")
        submission = (SKILL_ROOT / "SUBMISSION.md").read_text(encoding="utf-8")
        for heading in ("好任务", "好作品", "好效果"):
            self.assertIn(heading, submission)
        url = (SKILL_ROOT / "GITHUB_URL.txt").read_text(encoding="utf-8").splitlines()[0]
        self.assertTrue(url.startswith("https://github.com/"), url)


if __name__ == "__main__":
    unittest.main(verbosity=2)
