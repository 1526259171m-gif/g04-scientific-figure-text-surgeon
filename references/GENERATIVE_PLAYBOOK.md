# 生图/改图模型的局部编辑手册

确定性字形修补适合纯色/简单渐变底的精确文字；下列情况用它作主路风险较高：旧字压在照片、纹理、复杂渐变、曲线、网格、图标上；标题要在整块图形中自由重排；需要分式/矩阵等复杂公式排版；或平台明确要求先由生图模型执行。此时把模型限制成“局部修字工”，不要让它重画整张科研图。

## 1. 调用前

1. 先完整读输入并写好 `/app/work/plan.json`（字段见 `SCHEMA_AND_LIMITS.md`）；即使生成式路径也应保留精确旧串、新串、目标语言和紧框，必要时加 `draw_box` 明确模型允许触碰的区域。
2. 生成锁定提示词：

   ```bash
   python3 "$SK/scripts/figfix.py" prompt --plan /app/work/plan.json \
     --image /input/original.png --out /app/work/image_edit_prompt.txt
   ```

   脚本会把全部标签映射逐条写入，附上画布尺寸、目标语言与优先级；`DELETE` 条目明确要求连同标点、残影清理并匹配背景。提示词是英文，适合常见图像编辑模型；不要删掉其中的负向约束。
3. 查平台运行资源（例如 `environment/resources.yaml`、工具说明）实际提供的改图工具名称与参数。仅用已声明的工具；工具若可设 provider/model，按平台给定值。证据不足时先输出对现有原图的确定性结果，不空等网络服务。

## 2. 两种调用粒度

### A. 全图局部编辑

把原图作为参考图像传给编辑工具，要求同样的像素尺寸/比例、只改清单内标签、其他保持。适合修改处少、文字在原位可容纳或只需自然两行、背景色较干净的图。保存原始返回，不覆盖输入，不把工具生成的解释文字图当作结果。

### B. 局部裁剪—编辑—叠回（复杂背景优先）

1. 对每个标签（或互不相邻的小标签组）从当前工作底图裁出一块带上下文的区域，上下文至少包含 2–4 倍字高的周围图形；把裁剪左上偏移记入工作表。放大小区域到模型舒适分辨率时保持纵横比，并在提示词中列出裁图像的像素尺寸。
2. 生成时重申“这是局部 crop；保持框线/箭头延续与背景纹理；只替换/删除指定文字”。模型若只擅长整图，可给它原图作全局风格参照，但实际只把模型返回的局部墨迹变化叠回。
3. 叠回策略：对纯色修补用确定性的背景采样；对纹理/渐变，模型输出只允许替换局部区域并羽化边缘 1–2 px，边缘不得碰到不可改的线条。羽化/alpha blend 仅作用在允许区域内，框外直接复制当前工作底图的原始像素。
4. 先在 `/app/work/model_attempt_N.png` 上检查，再原子写入 `/app/output/figure.png`。不要用“原始原图 + 最后一个局部补丁”冲掉已经成功的其他标签；多补丁时应始终基于当前工作底图增量落盘。

通用局部裁剪提示词追加段：

```text
This is a LOCAL CROP of a scientific figure, offset (OX, OY) in the full image.
Only alter the specified text inside this crop. Keep the crop's exact pixel dimensions and aspect ratio.
Preserve every line, arrow, icon, fill gradient and background texture surrounding the text.
When removing a label, continue lines/textures naturally through the removed ink; no color block or ghost.
Return one edited crop image only. Do not add labels, annotations, borders, captions, or a new style.
```

模型返回尺寸若与裁剪不同，不得拉伸整张成品去凑尺寸；应等比处理为预期尺寸并只在局部 ROI 使用，或丢弃重试。

## 3. 四类场景的额外要求

### 错字/符号定点修正

```text
Edit in place, same typography and baseline. Replace only the exact old token by the exact new token.
Do not alter similar correct labels elsewhere. Do not translate, paraphrase, normalize case, or substitute Latin look-alikes for Greek letters, superscripts, subscripts, minus, inequality or unit symbols.
```

若模型把 `α` 写成 `a`、`β` 写成 `B`、`R²` 写成 `R2`、`μm` 写成 `um`，该次尝试判失败并指出精确码位。纯文本渲染可靠时回到 `figfix.py apply`。

### 术语转中文/英文/双语

```text
Use only the approved glossary spellings listed below; each label is a whole semantic unit.
For the Chinese-only version, leave no original English wording except approved kept abbreviations/symbols.
For bilingual, render both languages as a balanced stack with the approved order, clear gap, consistent hierarchy and centered alignment; neither language may be missing.
Do not invent a translation for a phrase absent from the glossary; keep it and flag for confirmation.
```

生成后模型可能整句意译、漏一项、多加英文副标题或语言错版——必须逐项对照词表与目标语言，不以“看起来像中文”通过。

### 公式/科学符号

```text
Treat every formula as an exact symbol sequence. Keep Greek theta/epsilon/alpha/beta/mu, true superscript and subscript placement, statistical signs ≥ ≤ ±, minus sign, multiplication dot, degree sign and unit spacing. Do not convert a formula into low-resolution plain text; preserve italic variables and upright units/numbers when the font rules require them.
```

复杂分式/矩阵建议先在可用原生工具里渲染带透明背景的公式字形层，再合成到修补后的底图；若只有生图模型且无法得到可靠上下标，把实际错误与未核验项写入台账。

### 长标题与删除

```text
Keep every qualifier, number, hyphen and symbol of the long title. Reflow only within its original band/whitespace: two balanced centered lines are allowed; keep original weight and hierarchy; reduce size only down to the stated readable floor. Never overlap stage icons or arrows.
For the deleted annotation, remove every glyph including parentheses/units/threshold punctuation and reconstruct the fill seamlessly. Keep the enclosing box, nearby icon and the caption beneath it unchanged.
```

若全图模型擅长排版但会把远处箭头画歪：将模型输出限制回标题带/注释框 ROI，远处像素从原图复制；若标题区本身是纯色矩形，确定性 `apply` 往往更精确。若模型删不净文字，可先让它只做修补底图（无字背景），再用 `figfix.py apply` 精确排新字；剩余鬼影用局部背景补片修掉。

## 4. 视觉/OCR 回读与诚实台账

对每个目标至少做：

1. **全图检查**：尺寸、方向、所有未改节点/图例/箭头/颜色、是否有新增边框或水印。
2. **局部放大检查**：新旧两图同一 crop 并排或上下查看：逐字读回（从最终图读，不从计划抄），对拼写、希腊、上下标、数字、单位、标点、语言逐个打勾；再读一遍邻近未改文字确认未被污染。
3. **删除检查**：放大原标签位置，确认没有淡影/半截笔画/矩形补丁边界；检查下方/穿过线条与图标连续。
4. **溢出/碰撞**：确认文字实测范围在容器内，离边框/箭头有可见留白，行距清楚，层级协调；全图模型一旦重绘非目标区域，不用“相似度还行”放行，回到局部合成或弃用该次结果。
5. **如实记账**：有 OCR/VLM 工具就记录实际读数、工具/模型、匹配判断；只有人眼/模型视图读回就记 `verification_method:"visual_readback"`，`ocr_readback:null`。对错字、漏译、溢出、未核验条目保持 `verified:false` 并写具体问题；只有全部通过给 `all_verified:true`。生成式路径的字体名、字号、墨迹框如只是估计请标为估计，不冒充实测字体匹配或像素不变式。

重复编辑反馈要短而具体，例如：`Label F02 expected exactly "R² ≥ 0.95" with true superscript ² and ≥; observed "R2 >= 0.95" — correct only that label, keep all other pixels.` 如连续两轮同一公式仍错，停止盲重试，改用确定性字体合成/原生公式渲染或如实报告。
