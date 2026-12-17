# Paper2Deck Evidence 3.0.0

把科研材料变成一场能按时讲完、有人追问时能翻回原件的报告。给 Agent 的入口是 [SKILL.md](SKILL.md)。适合从论文新建汇报、在单位模板中制作演讲稿，也适合保留既有对象的精确改稿。代码在本机处理材料，无远程模型调用。理解和写作由调用它的 Agent 完成。

## 实际工作单

将整个目录提供给 Agent，从 [SKILL.md](SKILL.md) 调用。处理平台实际案例时先读原始任务书，再运行下列入口。示例和验证文件不参与正式执行。

```sh
python -B scripts/intake.py --case /input/case.json --work /app/work/index
```

查看 intake.json 中的 workorder、office、files 和 identified_limits。结合原件填写 skeleton.json，另存到工作目录，按 [工作单指南](references/orders.md) 选择生成、局部编辑或迁移，并从下方 audit 步骤开始使用实际路径。页数和时限由输入决定，自动分配仅作为初值。没有另设全局最大页数，超过 200 页不自动展开空骨架。对大型论文应按页分批阅读，先核对时间能否覆盖全部要求。

脚本支持 CSV、TSV、XLSX 源单元格与原生图表的对应。见 [逐格取证](references/sources.md)。简单图表原位更新限单工作表常规数据区和同一类型、类别、系列及单位。复杂公式、共享图表、趋势线与误差线需单独核实，不能直接套用数值替换。图片只作为图片编辑，须保留边界、图例和原始说明。

## 从虚构示例开始

把本目录作为一个整体放在 Agent 可读的技能目录，或直接让 Agent 阅读 SKILL.md。以下示例仅演示接口，内容为自编的日志合并小实验。命令从本目录执行，输出放在外部的全新目录。Python 3.10+，开发测试用 3.12.3。已有依赖先用 probe 检查，缺少时在允许安装的环境中于虚拟环境执行 `python -m pip install -r requirements.txt`。无需安装本项目本身。

```sh
python -B scripts/run.py probe --case examples/case.json
python -B scripts/sources.py inspect examples/paper.md --work ../demo-work
python -B scripts/run.py audit examples/plan.json --case examples/case.json --work ../demo-work --out ../demo-audit
python -B scripts/run.py build examples/plan.json --case examples/case.json --work ../demo-work --out ../demo-out
```

**示意输出**（非正式结果）为 4 页、计划时长 120 秒、5 条引文。第 3 页原生表格中，预排序行是 18 ms 和 24 ms，乱序行是 39 ms 和 26 ms。第 4 页说明每种配置只运行一次且未测内存。打开 `../demo-out/evidence_map.json` ，从 s3 的 table.1 查回 A，再从 reverse.A 查到用它的其他页面。完成 [逐页复核](references/review.md) 前状态保持 partial。示例核对清单见 [gold.md](examples/gold.md)。

新任务可对 Agent 说「用 paper2deck-evidence 根据这些材料和给定母版做限时学术汇报，保留可编辑图表和讲稿，逐页附上可核查来源并复核导出件。」同时给实际原件、听众和格式要求。没有案例 JSON 时自行保存最小记录，例如 `{"case_id":"local-study"}`，或省略 audit、build、check 的 --case。平台上必须使用真实的 --case。相对路径按 plan 所在目录解释，--work 与 --out 相对于当前工作目录。在 Windows 终端同样显式传入工作目录，遇到中文显示问题可以设置 `$env:PYTHONUTF8='1'`。

示例第 3 页的两个差值来自同一方法在不同输入下的观测。点开 evidence_map.json 的 pages[2].derivations 可看到各自基线和公式。value_anchors 将四个单元格与原文中的方法名和数值绑定。coverage.json 汇总 5 个必讲项、按页配时、来源及覆盖范围。实例也是可复用的大纲模板，[计划字段规范](schemas/plan.schema.json) 供编辑器与本地可选的 jsonschema 检查。新案例必须换成真实材料和自己的主张。

获得 PDF 后的命令如下。若 build 已完成自动导出，跳过第一行。在第二行之后实际看完所有预览，在 ../demo-work/review.json 按页填写核查记录，再执行余下两行。

```sh
python -B scripts/run.py check examples/plan.json --case examples/case.json --work ../demo-work --out ../demo-out --no-render
python -B scripts/run.py sign-template --out ../demo-out --save ../demo-work/review.json
python -B scripts/run.py check examples/plan.json --case examples/case.json --work ../demo-work --out ../demo-out --no-render --signoff ../demo-work/review.json
python -B scripts/run.py verify --case examples/case.json --out ../demo-out
```

verify 只读核对清单、案例、结果约定和已复核的文件摘要。该命令返回 0 表示这些检查通过，交付进度另看 status。摘要仅用于发现文件版本错配，不能证明结论正确或复核者身份。遇到无法自动解析的契约仍需逐项人工核查。

## 运行条件

|能力|依赖及来源|
|---|---|
|基础审计与文本文档|Python 标准库。DOCX 取正文和表，复杂修订、脚注及嵌入对象须另查。|
|演示生成、检查|PyPI 的 python-pptx 1.0.2、Pillow、lxml、XlsxWriter。依赖范围见 requirements.txt，实测版本见环境记录。使用部分内部 OOXML 接口，升级前跑回归测试。默认母版来自 python-pptx 的默认包，示例文字与版式由本项目提供。|
|原 PDF 与页图|系统 Poppler 工具 pdftotext、pdftoppm、pdffonts，或环境已有 PyMuPDF，或 `python -m pip install pdfplumber pypdfium2`。可选 Tesseract 与对应语言包用于 OCR，识别结果必须回看原图。|
|真实放映页导出|PATH 中的 LibreOffice Impress。也可 --no-render 生成后用指定 Office 导出 presentation.pdf，再 check --no-render。Linux 上可用 fontconfig 查字体，选有授权且实际存在的中英文字体。|
|扩展检查|PyPI 的 jsonschema 4.18+ 可校验普通对象格式的 JSON Schema。复杂外部引用和自由文本约定由 Agent 核查。|

优先用现场预装版本。离线环境无依赖时不要反复联网。使用材料前确认授权及脱敏范围，产物中的原文摘录、讲稿和修改记录也可能受限。避免打开带宏的文件，勿执行材料附带的脚本。示例和测试均不依赖外部数据。

## 从输入到交付

1. 阅读原件、任务书与受众限制。按 [取证](references/sources.md) 定位物理页、段落、图表和模板占位符。证据要能支持主张并排除相反解读。
2. 按 [计划](references/plan.md) 写一份可重跑的 JSON。图表行和主张可单独绑定。audit 检查定位、原句、引用、数量和页数时限。短引文匹配只证明能找到字面片段，不能代替语义核实。
3. 按 [布局](references/layout.md) 生成新稿或修改原稿。原稿要保留的表格不要再写入 slide.table，原图和图表同理。给 original 页另写这些字段代表新增主视觉，须另给 boxes.visual。原有数据在讲稿或要点中核对，修改原生表格用 edits。render_report.json 的 starter_comparison 记录既有部件差异及留存表格值。
4. 读 validation.json、layout.json 和 render_report.json。修复后重跑，实际看图确认才可签核。[复核说明](references/review.md) 中的 check 要使用相同 --case、--work、计划和输出目录。签核会核对 PPTX、PDF 的 SHA-256。未核实的变更不能写为已通过。
5. 确认 result.json 与任务约定相符。核对 presentation.pptx、presentation.pdf、previews、speaker_notes.md、evidence_map.json 和 CSV。storyboard.json 是生成时的计划，重跑需另保留对应原材料和裁片。environment.json、revision_log.json、run_report.json、manifest.json 记录依赖、输入、耗时、警报、修订及文件摘要。run_log.jsonl 按阶段追加运行状态。timing.json 记录配时，slide_diff.json 记录原页和修改，content_map.json 与 compliance_checks.json 便于独立核对结果。命令计时包含脚本等待自动渲染的时间，未包括 Agent 编写与单独的外部操作。

## 异常恢复

|问题|处置|
|---|---|
|找不到材料、加密或损坏|在 missing 记录缺项，提取错误单列。寻找获准的原件，能确认的部分先保存。不能把不可读当作未报告。|
|无法提取图、公式仅有图像|对照原页保留轴、图例和条件，写清不可编辑区域。图无法确认时仅保留有文本支持的结论和定位。|
|页数或时长超限|优先保留核心比较和边界。合并解释、移动辅助细节到讲稿、重新分配秒数。配时是计划值。|
|母版不兼容、占位符不足、字体缺失|核对真实编号与画布，换同母版的合适版式，记录替代和未满足项。不能擅自套默认模板。|
|缺少 python-pptx|先保存 audit 及计划。已有无宏起始稿可运行 `python -B scripts/rescue.py 原稿.pptx --inspect`，再以 `python -B scripts/rescue.py 计划.json --out 新目录/presentation.pptx` 仅替换可唯一定位的文字。要求同顺序原页，不改母版及原备注，另交讲稿，结果记 partial。若现场有其他可编辑引擎也可按相同计划制作，逐项重验。|
|渲染不可用、PDF 页数不符|保留源文件和明确的错误，检查隐藏页、字体和导出设置。check --no-render 只读现有导出件。无真实导出不得声称已通过。|

脚本遇到证据硬错误会在生成前返回非零值。查输出目录的 validation.json 与 run_report.json。格式不合法或无写权限时先修正输入。missing_input 表示所需输入缺失，failed 表示阻断运行，partial 表示有未完成项，complete 需要实际签核。退出码 0 仍可能是 partial。示例的交付约定要求实际 PDF。若没有渲染器，build 仍保留 PPTX，但会返回 1 并指出缺少 export_artifact。用实际 Office 补导出后重新 check。数值匹配不能识别所有量纲、分组和修辞错误。分栏错序、复杂数学排版、动画、自定义放映、链接对象和跨平台字体须在目标软件另验。

## 使用边界

本目录只包含文本代码、操作说明、自编示例与测试。材料和模板由调用者在有权使用的环境提供，源文件、引文、讲稿或图片不会自动公开。所列依赖使用各自许可。本项目不捆绑任何第三方 Office、字体或论文。本目录未另行授予第三方素材的使用权。

## 复测与维护

```sh
python -B -m unittest discover -s tests -v
python -B tests/compare.py
python -B tests/compare_revision.py
```

回归测试使用临时目录。对照脚本比较基本可读性检查与额外来源审计的告警，计时只覆盖这些检查。正式对照需同输入、同模型与请求预算、同模板、同软件、同页数与时长，记录每轮墙钟时间、错误页、需人工改动页、不能判断项和失败次数。按案例分别报告，再比较重复运行中位数与范围。不能用本地模拟代替平台对照。

本版延续同一项目的 Paper2Deck 1.0 和 PaperTrace Slides 2.0。新增真实工作单解析、按来源单元格生成原生表图、原稿图表同步更新、跨尺寸重组、逐页改动追溯及版本影响分析。[验证记录](tests/validation.md) 列出条件、实测结果与边界。维护入口为 [项目仓库](https://github.com/zhangYN-max/potential-spoon/tree/main/paper2deck-evidence)。复现问题请附最小脱敏输入、版本、命令和出错页。升级解释器、渲染器或模板后重跑上述测试与实际导出。
