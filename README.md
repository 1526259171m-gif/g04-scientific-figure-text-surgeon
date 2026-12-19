# G04｜科研绘图·文字修正与中英双语排版

**scientific-figure-text-surgeon** 是一个面向科研位图的精确文字修补 Skill：按运行时给定的权威文本修正错字、希腊字母、上下标、单位和术语，制作指定语言版本，给长标题做平衡折行，并无痕删除指定注释；同时把“只动目标文字、其他像素保持原样”做成可重复验证的硬约束。

- 入口：[SKILL.md](SKILL.md)
- 参赛说明：[SUBMISSION.md](SUBMISSION.md)
- 核心引擎：[scripts/figfix.py](scripts/figfix.py)
- 字段与限制：[references/SCHEMA_AND_LIMITS.md](references/SCHEMA_AND_LIMITS.md)
- 生图/改图模型的局部编辑手册：[references/GENERATIVE_PLAYBOOK.md](references/GENERATIVE_PLAYBOOK.md)
- 离线自测：[tests/selftest.py](tests/selftest.py)
- 公开链接索引：[GITHUB_URL.txt](GITHUB_URL.txt)

## 设计思路

通用生图模型容易把整图重绘，或把 `α` 写成 `a`、删掉长标题限定语、误翻未要求翻译的标签。本作品采用**混合策略**：

1. **输入合同先行**：先读 `case.json`、`task.md`、`capability_scope.json`、`font_rules.json`、`terms.json`，锁定精确替换表、删除项、语言版本与保护项。
2. **精确定位、OCR 只作定位**：可选 Tesseract TSV 输出 `Lxxx/Wxxx` 框；没有 OCR 时允许视觉或像素框。替换文字只从题面/词表逐字复制，不让 OCR 猜拼写。
3. **确定性字形修补为默认主路**：旧框内重建底色 → 按指定粗细/风格加载已装字体 → 混排 Latin/CJK/希腊/上下标 → 平衡折行与字号搜索 → 仅将字形墨迹写回原图。只依赖 Pillow + NumPy。
4. **生成式局部编辑为增强**：遇到照片、纹理、穿过字形的曲线或复杂公式，用 `figfix.py prompt` 生成严格提示词，调用平台声明的图像编辑模型；局部 ROI 合成、逐步放大回读，保留原图非目标部分。
5. **可审计交付**：`figfix.py audit` 实测画布、像素差、允许框、删除后背景、行文本、字体文件与语言冲突，写出 `labels_check.json` 和满足 `output_contract` 的 `result.json`。任何溢出、篡改或未完成项都如实标为 `needs_review`，不伪造通过。

## 运行环境

- Python 3.9+，Pillow，NumPy（本包开发/自测：Python 3.12.14、Pillow 12.3.0、NumPy 2.3.5）。
- Latin 字体（Arial/Times/Liberation/DejaVu 等）与 CJK 字体（微软雅黑/Noto CJK/思源等）由系统提供；缺失字体时 `doctor` 如实列出。公式字形可自动回退到覆盖该字符的已装字体。
- Tesseract 可选，仅 `scan` 子命令使用；也可直接给像素框。
- 平台挂载：Skill 位于 `/skills/weekly-skill`，运行时输入 `/input`，中间产物 `/app/work`，结果 `/app/output`。

## 30 秒调用

```bash
export PYTHONDONTWRITEBYTECODE=1
SK=/skills/weekly-skill

python3 "$SK/scripts/figfix.py" doctor
python3 "$SK/scripts/figfix.py" inspect --input-dir /input --work /app/work
python3 "$SK/scripts/figfix.py" scan --image /input/original.png --work /app/work   # 可选定位
# 按 SKILL.md 第 3 节写 /app/work/plan.json

python3 "$SK/scripts/figfix.py" apply --plan /app/work/plan.json \
  --original /input/original.png --work /app/work --out /app/output/figure.png

python3 "$SK/scripts/figfix.py" audit --plan /app/work/plan.json \
  --original /input/original.png --candidate /app/output/figure.png \
  --work /app/work --output-dir /app/output --case /input/case.json
```

主要产物：`/app/output/figure.png`、`/app/output/labels_check.json`、`/app/output/result.json`。

## 自测

用装有 Pillow 与 NumPy 的 Python 运行：

```bash
PYTHONDONTWRITEBYTECODE=1 python tests/selftest.py
```

测试只在调用者当前工作目录创建临时 `/.figfix_selftest_<pid>`，完成后清理；全部合成图都在运行时生成，仓库与提交包不含任何二进制样例。共 15 项：英语拼写修正、相似词保护、确认词表转中文、双语两行、希腊/上标/单位、英文与中文长标题、删除、英文反向目标、宽字符符号回退、斜体字体、OCR 缓存框解析、像素篡改拦截、溢出拦截、语言锁拦截、提示词与包卫生。

## 实测快照

在 Windows 11、Python 3.12.14、Pillow 12.3.0、NumPy 2.3.5 上对自备合成科研图执行真实 CLI；这些是**自备样例结果，不是隐藏基准分数**。隐藏原图不在公开包内。

| 自备样例（对应题型） | 实际修正结果 | 实际字体/布局 | 输出框外改动像素 |
|---|---|---|---:|
| 英文免疫机制图（R01 型） | `MAPs → MMPs`；`MAPKs` 与已正确 `MMPs` 保留 | Arial Bold 46 px，单行居中 | 0 |
| 算法流程图（R02 型） | 五节点 → `输入数据 / 数据预处理 / 特征提取 / 模型训练 / 输出结果` | Microsoft YaHei Bold 34 px；未在词表的 `OK?` 原样 | 0 |
| 同图双语自备变体 | 五节点各保留英文在上、中文在下 | Arial Bold + Microsoft YaHei Bold，29 px，两行，间距 ≥3 px | 0 |
| 横版公式流程图（R03 型） | `β-SMA → α-SMA`，`R2 ≥ 0.95 → R² ≥ 0.95`，`10 um → 10 μm` | 真实希腊字母、上标 ²、微米 μ；Arial Bold 43–44 px | 0 |
| 技术路线图（R04 型） | 2 词旧标题 → 8 词完整长标题，自动平衡为两行；删除 29 字符阈值注释 | Arial Bold 45 px；删除区恢复纯色底，红图标/下方标题/阶段框逐像素保留 | 0 |
| 中文长标题自备变体 | 25 字完整保留；在“与”后断行，不拆“空间”一词 | Microsoft YaHei Bold 45 px，两行居中 | 0 |
| 中文→英文反向目标 | `输入数据 → Input Data` | Arial Bold 48 px，目标 `en` 自检通过 | 0 |

负向验证：在输出非目标角落改 1 个像素，审计立即报 `changed_pixels_outside_allowed ≥ 1`、`all_verified:false`、退出 2；将长标题限制在过小区域且设字号下限 30 px/仅 1 行，输出保留诊断版但 `overflow:true, verified:false`、退出 2；把英文锁定案例替换成中文，审计报语言冲突、退出 2；把斜体/希腊/上下标字符送入字体栈，实际选到含 Italic/Oblique 的拉丁面并对缺字字符回退。

**未声称的项目**：本地未安装 Tesseract，因此未声称实跑过真实 OCR 准确率；合成样例不覆盖照片纹理背景或超复杂 LaTeX 分型公式；这些路径的边界与升级方法已写入参考文档。

## 引用与独立性

核心实现为本作品原创。设计前查阅了题面、公开案例输入契约及社区中已公开的同类作品以核对命名习惯（如 `labels_check.json` 的常用字段）；没有复制其代码或资产。若继续迭代，建议先补真实运行时 OCR/视觉回读与更多隐藏风格样例，再调整字体回退与布局边界。
