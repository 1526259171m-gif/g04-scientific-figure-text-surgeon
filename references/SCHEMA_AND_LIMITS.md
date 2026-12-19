# figfix 命令、字段与适用边界

## 1. 命令速查

以下命令均可用 `python3 /skills/weekly-skill/scripts/figfix.py ...` 调用。

| 子命令 | 作用 | 关键输出 / 退出码 |
|---|---|---|
| `doctor` | 报告 Python、Pillow、NumPy、FreeType、Tesseract 与可用字体 | stdout JSON；Pillow/NumPy 缺失返回 2 |
| `inspect --input-dir /input --work /app/work` | 读 `case.json`、`task.md`、规则、词表与原图元数据 | `work/inspect_report.json` |
| `scan --image ... --work ... [--lang auto] [--psm 11]` | 可选 Tesseract TSV 扫描，生成 OCR 定位框 | `work/ocr_scan.json`，stdout `Lxxx/Wxxx` 表 |
| `apply --plan ... --original ... --work ... --out ...` | 按台账确定性修补并写图 | `work/render_record.json`；全部条目 verified 为 0，否则 2 |
| `audit --plan ... --original ... --candidate ... --work ... --output-dir ... --case ...` | 像素不变式、语言锁定、产物合同检查并写两个 JSON | 通过 0，否则 2；无论结果均写出诚实报告 |
| `prompt --plan ... --image ... --out ...` | 为平台图像编辑模型生成严格提示词 | UTF-8 文本；不调用网络 |

所有命令不访问网络、不写提交包目录。中间文件只写 `--work`，产物只写 `--out` / `--output-dir`。`PYTHONDONTWRITEBYTECODE=1` 可避免遗留字节码；脚本自身亦设置 `sys.dont_write_bytecode=True`。

## 2. 坐标与背景约定

- 坐标以原图像素左上为原点，`bbox=[x0,y0,x1,y1]`，右下边界为开区间。`apply` 会把反向角点规范为 `x0<=x1,y0<=y1`，越界裁剪到画布；裁剪后宽或高小于 2 px 即报错。
- `bbox` 是旧墨迹紧框。OCR 的 word/line 框若漏掉抗锯齿边缘，可整体外扩 1 px；不要外扩到邻近框线/箭头。`erase_pad` 可在擦除时额外外扩，但 `draw_box` 仍应保留边界内膜。
- `background:"auto"` 在旧框外 1–4 px 环带取量化主色并求该簇中位色；适合纯白/浅色/纯色填充。纯色的 `text_color:"auto"` 取与背景色距离大的像素中最密集的颜色簇，避免把抗锯齿混合边缘当作文字色。
- `background:"horizontal"` 逐行用左右相邻 3 px 中位色线性插值；`"vertical"` 逐列用上下相邻色插值。仅适合简单线性渐变，不重建纹理、照片或曲线。
- `draw_box` 省略时，`apply` 从旧 bbox 沿同底色像素向左右、再向上下扩展，遇到明显异色停住，得到最大轴对齐空白区；在此区域内保留约 6% 旧字高的内边距（至少 2 px）。着色节点内部可得到节点内空白，不会跨过轮廓。

## 3. `/app/work/plan.json` 参考

```json
{
  "case_id": "G04-R0X",
  "target_language": "en|zh|bilingual",
  "edits": [
    {
      "id": "E01",
      "action": "replace",
      "old_text": "旧文本",
      "new_text": "新文本",
      "bbox": [x0, y0, x1, y1],
      "scan_id": "W001",
      "style": "sans",
      "bold": false,
      "italic": false,
      "font_family": "Arial",
      "latin_font_family": null,
      "cjk_font_family": null,
      "font_file": null,
      "latin_font_file": null,
      "cjk_font_file": null,
      "font_size": 36,
      "min_font_size": 24,
      "max_lines": 2,
      "forced_lines": ["第一行", "第二行"],
      "max_width": 800,
      "max_height": 180,
      "draw_box": [x0, y0, x1, y1],
      "align": "center",
      "line_gap_ratio": 0.20,
      "line_gap_px": null,
      "color": "#111827",
      "background": "auto",
      "erase_pad": 0,
      "background_tolerance": 22,
      "padding_px": 3,
      "min_scale": 0.62,
      "term_source": "terms.json#/terms/0",
      "needs_confirmation": false,
      "notes": ""
    }
  ],
  "untouched": [{"text": "相似但正确的标签", "reason": "题面明确保留"}],
  "untranslated": []
}
```

实际使用时只写需要的字段，勿保留无意义 `null`。`bbox` 与 `scan_id` 至少要有一个；同时给出时 `bbox` 优先。`new_text` 可用别名 `text`/`corrected_text`/`target_text`；旧文本可用 `original_text`，顶层 `edits` 可用 `labels` 或 `patches`。

### 选择决策

| 任务特征 | 推荐字段/路径 |
|---|---|
| 单词级错字或单位 | 一个 edit 指向该词；`new_text` 仅替换后的完整词；`align:"center"`；原粗细与近似原字号 |
| 希腊字母/上下标/单位公式 | 原样复制 Unicode/给定公式；若规则要斜体变量设 `italic:true`；若要衬线设 `style:"serif"` |
| 词表转中文 | 每个节点标签一个 edit；`target_language:"zh"`；中文走 CJK 字体；保留词表指定的缩写 |
| 英文/中文/双语 | `target_language` 明确锁定；双语 `new_text` 用 `\n`；`max_lines:2`；行距比例 0.20–0.28 |
| 长标题 | `new_text` 完整；`max_lines:2` 或规则值；`min_font_size` 可读；`align:"center"`；允许工具在空白内平衡折行 |
| 删除注释 | `action:"delete"`，`new_text:""`；`bbox` 覆盖全部旧字与标点，避开图标/框线；保留下方内容 |
| 文字压曲线/纹理/边框 | 确定性纯色补片可能切断下层图形；缩小框仅覆盖独立字形并考虑生成式局部修补 |

## 4. 字体与渲染

- 字体发现路径：`FIGFIX_FONT_DIRS`（用系统路径分隔符分隔）、Windows 系统/用户字体、macOS 系统/用户字体、Linux `/usr/share/fonts` 等。支持 `.ttf`、`.otf`、`.ttc`，TTC 会优先选 SC/CN/YaHei/SimSun 等中文面。
- 角色顺序：`sans` 拉丁优先 Arial/Liberation Sans/DejaVu Sans/Noto Sans/Segoe UI；`serif` 优先 Times/Liberation Serif/DejaVu Serif/Noto Serif；`mono` 优先 Consolas/DejaVu Sans Mono/Liberation Mono；CJK 优先 Microsoft YaHei/Noto Sans CJK SC/Source Han Sans SC/思源黑体等，再回退宋体/黑体/文泉驿/DengXian。
- 斜体通过 `italic:true` 选择真正 Italic/Oblique 拉丁字体；CJK 没有可用斜体面时回退直立。显式 `font_file` 覆盖拉丁主字体，`cjk_font_file` 覆盖中文字体。
- 混排：汉字/全角标点/日韩假名走 CJK 面；拉丁、数字、普通标点优先拉丁主字体；主字体缺该字形的希腊/数学/上下标字符会自动搜索 DejaVu、Noto Math、STIX、Cambria、Segoe UI Symbol 等已装字体。实际使用的每个字体文件会记录到 `font_files`，不虚报。
- `italic` 等样式只是按规则选择字形；若原图使用复杂数学排版（分式、根号、矩阵、多级上下标布局、连接结构式），线性 Unicode 排字与生成式模型都可能失真，应如实记录限制并按任务要求选择更强的原生矢量/公式渲染工具或图像模型。
- 预览检查时放大输出标签，确认字体替换后字形完整无豆腐块；`apply` 遇缺字会报错并停止该次渲染，`audit` 不会把缺字报为通过。

## 5. 折行、字号与位置算法

1. 短标签默认尝试单行。新文本比旧文本长超过约 35% 且未指定 `max_lines` 时，允许最多 3 行；显式 `max_lines` 始终优先（强制最小 1）。
2. 英文/拉丁按空格分成词；CJK 按字切分，句读标点粘在前一单位。动态规划先最小化行数，再用各行余量平方和最小化“长短腿”，得到均衡两行或三行，不增删单词/字符。
3. 中文 Han–Han 边界如果没有标点/空格，默认给较高断行代价；句末标点及常见虚词后（的、了、和、与、及、在、为、以、将、被、对、由、从、中、后、前等）代价低。框极窄时仍允许任意字间断行而不溢出或丢字。
4. 字号从 `font_size`（或旧字高 ×1.22 估计）逐像素下降到 `min_font_size`，取首个在允许宽高内排下的布局。1 px 级离散搜索保证结果可复现。
5. 默认在新旧框中心对齐；`align:"left"` 保留旧左起笔位置，`"right"` 保留右边界；最终位置夹紧到 `draw_box` 的空白内。记录 `tried_px`、`accepted_px`、实际行、字号、行距、墨迹框。
6. 达到可读字号下限仍放不下时，不删词、不伪报成功：写诊断图和 `fit:false,overflow:true,verified:false`，退出 2，提示加宽允许区、增加行数或调整字号下限。

## 6. `labels_check.json` 与 `result.json`

写出前会检查 `allow_nan=False`，所有数值为有限数或 `null`。主要字段：

- 顶层：`schema_version,case_id,target_language,language_mode,total_labels,total_corrections,verified_count,failed_count,all_verified,edit_method,summary,pixel_audit,labels,untouched,untouched_labels,untranslated,warnings,limitations`。
- 每条 `labels[]`：身份/动作/别名（`original_text,old_text,corrected_text,target_text,new_text,expected_text`）；语言（`language,target_language,language_mode`）；几何（`bbox,old_bbox,erase_box,allowed_draw_box,new_bbox,rendered_bbox,measured_ink_bbox`）；排版（`lines,line_count,line_gap_px,font/font_family,fonts,font_files,size_px/font_size_px,text_color,background_color,size_search,fit,overflowed`）；真实审计（`verified,verification_method,ocr_readback,old_ink_pixels,changed_pixels_in_edit,erased,issues`）；可选 `term_source,needs_confirmation,notes`。
- 删除条目的 `corrected_text/new_text` 为空串，`new_bbox/rendered_bbox` 为 `null`，`erased:true` 仅当旧框实际改变且最终像素补片等于重建背景的 SHA-256 记录。
- `result.json`：`case_id,status,all_verified,edit_method,target_language,figure,labels_check,pixel_invariance,warnings,uncertainty`，并把 `case.json.output_contract` 每个键（如案例另有必填字段）按其 `value` 默认镜像到根层。若合同要求的文件不存在，状态为 `needs_review`、`all_verified:false`。
- `labels_check.all_verified` 与逐条 `verified` 只描述确定性字符合成和像素/几何检查，以及显式语言自检；没有做 VLM/OCR 读回时 `ocr_readback:null`，绝不声称做过语义 OCR 或人工审美验证。`target_language` 为 `auto/preserve_original` 时跳过语言规则，实际运行应由执行者从合同确定。

若目标是 `en` 而替换文本含汉字，`audit` 产生 `target_language=en 但替换文本含汉字` 并使审计失败。`zh` 对纯公式/缩写只给必要提示；`bilingual` 要求替换文本同时有汉字和拉丁字母。若题面仅要求某标签保留纯符号，可避免把整图目标误写成 zh/bilingual，或按实际要求处理警告。

## 7. 已知限制与升级路径

- **公开包不含隐藏原图正文**：这里只验证了自备合成图和真实脚本行为，不把任何自备图的分数或文字冒充隐藏基准结果。真实案例字体/字号/背景更复杂时，以运行时读到的规则和实际审计为准。
- **背景复杂度**：旧标签在纯色或简单线性渐变节点内最可靠；照片、水彩、强噪声、透明叠层、穿过字形的曲线/箭头，纯填充可能留下矩形色差或切断线条，应改用局部生成式修补、蒙版合成或原图编辑工具，并做视觉回读。`horizontal/vertical` 仅重建线性插值，不等同于完整图像修复。
- **定位**：`scan` 依赖 Tesseract 可执行程序及语言包；本包开发环境未安装 Tesseract，因此本地实跑了无 Tesseract 时的可行动报错、缓存 `scan_id` 的解析逻辑，未声称做过真实 Tesseract OCR 准确率基准。OCR 对希腊字母、旋转小字、装饰字体可能漏检/误读，框只是定位，必要时用视觉或手动像素框。
- **字体**：运行镜像若没有覆盖目标文字的字体，会选择不到有效字形并失败退出；需要平台提供常见 Latin/CJK 字体或 plan 指显式 `font_file`。中文无真斜体会回退直立；可变字体尝试固定 Regular，极端情况下仍可能比原图偏细。
- **像素格式**：`original.png` 读取后转 RGB，输出保留宽高、常用 DPI 与 ICC（若存在），Alpha 通道不单独保留；半透明背景上的标签应改走原生 RGBA 工具或图片编辑模型。JPG/PDF 属于重新编码/重建场景，不在默认路径。
- **合并/重叠目标**：同一像素区域不应同时被两条 edit 写入；术语表密集且相邻标签框重叠时，先确认每个框只含该标签。
- **生成式路径**：质量受平台提供的模型、视觉回读工具与预算限制；无法确认的逐字准确、公式、语言版本须如实记录为未全验。任何模型输出都需全图与局部放大检查，不把图像生成成功当作文字正确。
