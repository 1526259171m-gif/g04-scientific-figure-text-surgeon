---
name: scientific-figure-text-surgeon
description: >-
  修复科研位图上的错字、漏写或错误的希腊字母/上下标/单位，按已确认词表制作中文、英文或中英双语标签，处理长标签换行并删除指定注释，同时保持其他图形逐像素不变，最终真实写出 figure.png、labels_check.json 与 result.json。适用于带 /input/case.json、original.png、task.md、font_rules.json、capability_scope.json（及可选 terms.json）的科研绘图文字排版任务。
---

# 科研绘图文字修正与双语排版：精确标签外科

## 0. 任务与交付

你是运行时执行者，不是只给建议的顾问。输入以 `/input/case.json` 和 `/input/task.md` 为准；平台通常还挂载 `/input/original.png`、`font_rules.json`、`capability_scope.json`，有些案例带 `/input/terms.json`。必须以给定文字为准完成**实际可用的位图**，并在 `/app/output/` 写出：

1. `figure.png`：改好的图，文件名及位置以 `case.json.output_contract` 为准；
2. `labels_check.json`：逐标签核对记录，写实际渲染行、字体、字号、包围盒、是否清除/溢出/验证；
3. `result.json`：至少含 `case_id`，并把 `output_contract` 的每个字段镜像到根层。

本包工具在 `$SK/scripts/figfix.py`，令 `SK=/skills/weekly-skill`（若包在别处，用当前 `SKILL.md` 所在目录）。只依赖 Python 3 + Pillow + NumPy；Tesseract 仅用于**定位**文字，绝不把 OCR 猜测当作正确拼写。

**优先级固定**：文字/数字/符号逐字准确、语言版本正确、排版清楚不遮挡、非目标图形/关系保持。为塞进版面而删限定语、单位、上下标或翻译未要求翻译的标签属于失败。

## 1. 先读合同，锁定“改什么、不改什么”

用一次 `inspect` 读取环境并把原始输入摘要存入工作目录，随后亲自读完整 `task.md`、规则和词表：

```bash
export PYTHONDONTWRITEBYTECODE=1
SK=/skills/weekly-skill
python3 "$SK/scripts/figfix.py" doctor
python3 "$SK/scripts/figfix.py" inspect --input-dir /input --work /app/work
```

若 `python3` 没有 Pillow/NumPy，改用当前 DSH 运行时带这两个包的 Python 解释器，不要把包或密码写到别处。`inspect` 保存 `/app/work/inspect_report.json`；控制台会列出本机 Latin/CJK 字体与 Tesseract 状态。

从输入提炼并写入 `/app/work/plan.json` 之前的核对单：

| 项目 | 从哪里读 | 必须得到的值 |
|---|---|---|
| 案例与交付 | `case.json` | `case_id`、`output_root`、`output_contract` 全部字段与文件名 |
| 改动清单 | `task.md` 每条编号/表格/引号/箭头 | 精确旧串 → 精确新串；删除项；是否要求所有出现处 |
| 术语 | `terms.json` 全部条目（可能是 list/dict/嵌套，按实际结构读） | 每条已确认写法及原样保留项；不自行补译 |
| 目标语言 | `capability_scope.json`、`font_rules.json`、`task.md` 的明确结论 | `en` / `zh` / `bilingual`；中文题面不等于中文成图 |
| 保护项 | 规则、题面“保持不变/不改” | 相似但正确的标签、非目标文字、图标、箭头、框、曲线、配色 |
| 字体规则 | `font_rules.json` 与目视原标签 | 字体风格、粗细、斜体、字号层级、最小可读字号、对齐、行距 |

**语言锁定**：要求保持英文的图稿只改指定英文标签，不因指令是中文而翻译整图。要求 `zh` 的术语标签只输出确认的中文（术语表明确保留的缩写/符号例外）；要求 `bilingual` 时同一标签同时保留规定的两种语言，按题面规定顺序（未规定且源图为英文时用“英文在上、中文在下”）排成协调的两行，不额外生成未要求版本。

## 2. 定位：OCR 只给框，权威文字只抄输入

先尝试可选的 Tesseract 定位（输出 `/app/work/ocr_scan.json`）：

```bash
python3 "$SK/scripts/figfix.py" scan --image /input/original.png --work /app/work
```

终端逐行打印 `L001 | 文本 | [Wxxx 词 bbox]`。`Lxxx` 是整行框，`Wxxx` 是词框。可加 `--psm 6` 处理规则段落，或 `--lang eng+chi_sim` 指定已装语言。若提示没有 Tesseract：使用你可用的视觉/OCR/图像工具读原图，给出像素框；仍没有视觉工具时，用 Pillow/NumPy 按前景色与背景色的行/列投影定位文字块。不要停在“没有 OCR”；`apply` 只需要 `bbox` 或缓存中的 `scan_id`。

定位规则：

- `bbox=[x0,y0,x1,y1]` 是**旧标签墨迹的紧框**，建议含 1–2 px 抗锯齿余量；框内不能含边框、箭头尖、图标或邻近标签。长标签可整体重打，也可按词/行分别建 edit。
- 文本里的旧串以 `task.md` 为准；OCR 读成 `0/8/€/R2/um` 只说明位置，不改变正确字符。希腊字母 θ/ε/α/β/μ、`≥ ≤ ± × · − °`、上标 `²³⁻⁶`、下标 `₂` 等必须从题面原样复制。
- 只改任务点名的标签。`MAPs → MMPs` 时已正确的 `MMPs`、相似的 `MAPKs` 等不得顺带改。若规则要求替换所有出现处，每条出现都建 edit；只要求某一节点时按位置与上下文锁定它。
- 若多个旧行同属一条要整体翻译的标签，优先用整行/整块一个 edit，避免残留英文碎片；同时保证框不含节点轮廓。

## 3. 建立编辑台账 `/app/work/plan.json`

每个目标一条 edit。骨架：

```json
{
  "case_id": "G04-R04",
  "target_language": "en",
  "edits": [
    {
      "id": "T01", "action": "replace",
      "old_text": "旧标签原文", "new_text": "完整长标题原文（一字不减）",
      "scan_id": "L001",
      "style": "sans", "bold": true, "italic": false,
      "font_size": 45, "min_font_size": 24,
      "max_lines": 2, "line_gap_ratio": 0.20,
      "align": "center", "color": "auto"
    },
    {
      "id": "D01", "action": "delete",
      "old_text": "要无痕删除的完整注释", "new_text": "",
      "bbox": [x0, y0, x1, y1]
    }
  ],
  "untouched": [
    {"text": "Task 明确保留的相似正确标签", "reason": "protected look-alike"}
  ]
}
```

可用字段：

- 定位：`bbox` 或 `scan_id`。都未给会明确报错。
- 动作：`action: "replace"`（默认）或 `"delete"`（`new_text` 空也按删除）；`keep` 只记账不写像素。
- 文案：`old_text` 供台账/定位；`new_text` 是机器最终逐字渲染的内容。需强制换行时直接写 `\n`，中文换行也会自动在平衡位置折行。
- 字体：`style` 为 `sans|serif|mono`；`bold:true/false`；支持真正斜体的拉丁字体可设 `italic:true`（如公式变量）。`font_family`/`latin_font_family`/`cjk_font_family` 或显式字体文件可用。`font_rules.json` 写 Arial/Helvetica/思源黑体/微软雅黑等无衬线则 `sans`；Times New Roman/宋体等 `serif`；等宽 `mono`。规则说保持原字体时按原图目测风格。中文会自动走 CJK 字体，希腊/数学符号缺字时自动回退到覆盖该字符的已装字体，实际字体文件写入台账。
- 尺寸：`font_size` 省略时由原标签高度估计；建议关键标签明确给原字号。`min_font_size` 来自规则；未给时默认约原估计字号的 0.62，且不低于 8 px。`min_scale` 可代替下限比例。
- 排版：`max_lines` 限制行数；默认短替换 1 行，明显变长时最多 3 行自动平衡折行。`max_width`/`max_height` 可再限制；`forced_lines`（别名 `lines`）给精修行拆分，必须在去空白后与 `new_text` 完全相等。`align`：`center` 默认，或 `left`/`right`。`line_gap_ratio` 默认 0.20；`line_gap_px` 可给固定像素。`draw_box` 明确允许排版区（建议让工具自行从旧框向周围同底色空白扩张）。
- 颜色与底色：`color:"auto"` 从旧字形核心取色；也可 `#RRGGBB`。`background:"auto"` 取旧框周围主背景色；纯色可写 `#RRGGBB`；简单线性渐变可写 `"horizontal"` 或 `"vertical"`。`erase_pad` 默认 0，可加 1–2 px 清余边（勿吞框线）。
- 台账：可带 `term_source`、`needs_confirmation`、`notes`，以及顶层 `untouched`、`untranslated`。

### 四类场景的判断规则

**A. 定点错字/符号/单位**

`new_text` 只改任务指定的字形：例如 `MAPs → MMPs`、`R2 → R²`、`um → μm`、`β → α`。保持大小写、空格、标点、单位指数；`µ`(U+00B5 微符号) 与 `μ`(U+03BC 希腊 mu) 以输入给定码位为准。用原大小/粗细/颜色与原对齐；替换词宽度略变时居中或保持起笔对齐。若同词多处出现而任务说“所有/全部”，所有处一个不漏。

**B. 按确认词表转中文 / 双语**

逐条遍历 `terms.json` 的已确认对应；不得用模型自由翻译替代词表。原文中的英文缩写、公式、变量、数字若词表/题面规定保留，就原样保留在译文中（渲染器可混排 CJK 与 Latin）。`target_language:"zh"` 的新文本不得无故夹带原英文整词；`target_language:"bilingual"` 用 `英文\n中文` 或题面规定顺序，两行都完整，`max_lines:2`，`line_gap_ratio:0.20–0.28`，同层级节点字号一致、居中。词表缺项不得杜撰，保留原样并登记。

**C. 多标签文字与公式**

每个公式独立定位、独立抄写。优先让字体按真实 Unicode/数学字形渲染：例如 `α-SMA`、`R² ≥ 0.95`、`10 μm`、`θ/ε/Δ/Σ`、`CO₂/H₂O`、`10⁻⁶ m²·s⁻¹`。字体规则指定变量斜体时给拉丁部分 `italic:true`，指定衬线给 `style:"serif"`。不要用 `R2` 冒充 `R²`，不要把 `≥` 写成 `>=`。复杂分式、矩阵、多行上下标如果无法由 Unicode 线性字形准确表达，改用第 6 节生成式局部重排并逐字回读。

**D. 长标题与阈值删除**

长标题 `new_text` 保留全部限定词、连字符、数字、符号和大小写；设 `max_lines:2`（规则允许可 3），`align:"center"`，`min_font_size` 遵守规则（未给则先取原字号的 0.60–0.65，且 ≥ 可读下限）。工具从旧框向同色空白扩张，优先在短语边界平衡折行；中文在标点/常见虚词后断行，避免把“空间、单细胞、多组学”等术语拆开。只有版面确实放不下才逐像素降字号，不横向压扁、不删词。删除时 `bbox` 覆盖整条旧注释（含括号、阈值、单位、标点），排除相邻图标与框线；删除后用检查确认区域变成干净的局部背景、无残笔，并保持下方标题/图标/箭头。若文字跨在曲线、网格或复杂纹理上，纯色填充会切断下方图形，须改用第 6 节图像修补。

## 4. 执行确定性文字修补

```bash
python3 "$SK/scripts/figfix.py" apply \
  --plan /app/work/plan.json --original /input/original.png \
  --work /app/work --out /app/output/figure.png
```

`apply` 永不改原图；它按原图坐标逐个：在旧框内重建背景 → 按给定字体渲染精确字形 → 只在字形墨迹处写回原倍率 PNG。未触碰区域保持原始 RGB 像素。输出 `/app/work/render_record.json`，退出码 `0` 表示每条 `verified:true`；`2` 表示已有诊断版但至少一条溢出/字体/字符等检查失败，必须读打印的 `issue`。常见修正：把 `max_lines` 放开到规则允许、扩大真正的空白 `draw_box`、恢复原字号或放宽 `min_font_size`、修正 `bold/style/italic`、或对含图形穿过的区域走第 6 节。

## 5. 强制像素审计并写结果

```bash
python3 "$SK/scripts/figfix.py" audit \
  --plan /app/work/plan.json --original /input/original.png \
  --candidate /app/output/figure.png --work /app/work \
  --output-dir /app/output --case /input/case.json
```

`audit` 实测原图/输出图并写出 `labels_check.json` 与 `result.json`。只有下列条件全部成立才返回 `0` 且 `all_verified:true`：候选哈希等于刚渲染记录；画布不变；确有可见修改；每条替换的字形实测框非空且位于允许区、实际行拼接等于给定新文本、无溢出；每条删除的区域等于重建的干净背景且有可见旧墨变化；**允许框之外的改动像素数恰为 0**；target_language 自检无冲突。返回 `2` 时仍落盘诚实报告，状态为 `needs_review`：按 `issues`/`warnings` 修 plan 后重跑 `apply` 与 `audit`，不要手改 `verified` 或像素数。

`labels_check.json` 同时提供常用键与明确定义：`case_id,target_language,total_labels,total_corrections,verified_count,all_verified,edit_method,pixel_audit,labels[],untouched[],untranslated[],warnings[],limitations[]`；每条 label 有 `id,action,original_text,old_text,corrected_text,target_text,new_text,expected_text,language,target_language,bbox,old_bbox,erase_box,allowed_draw_box,new_bbox,rendered_bbox,measured_ink_bbox,lines,line_count,line_gap_px,font,font_family,font_files,size_px,font_size_px,text_color,background_color,size_search,fit,overflowed,verified,verification_method,ocr_readback,old_ink_pixels,changed_pixels_in_edit,erased,issues`。若案例题面点名要某些自定义字段（如 `term_source`、`needs_confirmation`、特定别名），在不改动任何实测值/不虚报 `verified` 的前提下向相应标签补键，再重跑 `audit` 前先保存自己的补充。`ocr_readback` 在未实际做 OCR/VLM 回读时保持 `null`，不得伪造读数。

`result.json` 会自动含 `case_id`、根层 `figure` 与 `labels_check`（以及 `output_contract` 的其他键）、`status`、`all_verified`、`edit_method`、`target_language`、`pixel_invariance`、`warnings`、`uncertainty`。检查它存在、是有效 UTF-8 JSON、`allow_nan=False`、声明的文件真实非空。平台可能只评估最终文件，不评估你的口头解释；不要只交方案或把半成品写到错误目录。

## 6. 生成式局部编辑路径（平台提供生图/改图工具，或确定性排字不适配时）

本 Skill 的混合原则是：**精确文字优先确定性字形合成；复杂背景修补/自由重排才让生图模型做局部外科**。若 `environment/resources.yaml` 或工具列表声明了图像编辑模型，并且目标文字在照片、纹理、强渐变、穿过图标/曲线、复杂数学排版上，按下述方式调用，而不是让模型整图重绘：

1. 先完成第 1–3 节的输入核对与 `plan.json`，为每条设紧框及足够但受保护的 `draw_box`。运行：
   ```bash
   python3 "$SK/scripts/figfix.py" prompt --plan /app/work/plan.json \
     --image /input/original.png --out /app/work/image_edit_prompt.txt
   ```
2. 使用运行时实际声明的生图/编辑模型工具，传入**原图**与提示词全文。只输出要求语言版本；保持原像素尺寸/纵横比/构图。工具若支持 mask，将 mask 限定在各标签框/排版区并略羽化；若只支持参考图，明确“局部编辑、其余保持原样”。多标签案例可先整图一次或以标签组局部裁切，但所有局部结果必须叠回同一工作底图，不能互相覆盖丢失前面成果。
3. 生成到 `/app/work/model_attempt_N.png`；不要覆盖原图或已验证版本。先查尺寸/非空，再查看全图与每个目标放大裁剪，做**逐标签实际回读**：从左到右逐字符核对大小写、希腊字母、上下标、单位、空格、语言、标点；检查删干净、无溢出/压线/重影、未要求处未变。模型生成文字有误时，将具体错误写进下一轮反馈；最多按预算做少量定向重试，不自称通过未做的检查。
4. 若模型输出仅在排版区有效，可用 Pillow/NumPy 将生成图对应局部区域贴回原图底图（alpha/羽化仅限框内），保持框外逐像素不变；若模型只改坏单个残留字，优先回到确定性 `apply` 的分层修补。最终图写入 `/app/output/figure.png`。
5. 生成式结果的 `labels_check.json` 须如实记 `edit_method:"localized_image_edit_model"`、每条实际回读 `ocr_readback`、`verified`（仅实际核对匹配才 true）、位置/语言/字体估计（未实测的数值不要编造）、生成轮次、问题与残余限制；`result.json` 同样含 `case_id` 与合同全部字段。缺少某项真实测量就写 `null`/说明，并以 `all_verified:false` 表示未全验；不要照抄确定性路径的字体或像素数据。只有实际核验全部通过才把状态写 `ok`。

生成模型是“修饰复杂局部”的工具，不能取代输入文字、语言表与最终核对。

## 7. 完成前的最后闸门

- [ ] 每条要求（含所有术语/重复出现处）都有对应实际改动或删除；无多改。
- [ ] 新文本逐字来自输入；所有科学符号、数字、单位、限定词保留；目标语言正确。
- [ ] `apply` 与 `audit` 返回 0，或你已按失败项重跑直到通过；没有把 `needs_review` 说成完成。
- [ ] `/app/output/figure.png`、`/app/output/labels_check.json`、`/app/output/result.json` 均存在非空，PNG 可解码且尺寸未变。
- [ ] `result.json.all_verified=true`、`labels_check.json.all_verified=true`、`pixel_audit.changed_pixels_outside_allowed=0` 只有在真实测得时成立。
- [ ] 最终答复简短列出实际产物、每条修正/删除及真实审计结果；不复述密钥或环境凭据。

详细字段、故障修复和适用范围见 `references/SCHEMA_AND_LIMITS.md`；需要设计新的生成式提示词或局部排版时读 `references/GENERATIVE_PLAYBOOK.md`。
