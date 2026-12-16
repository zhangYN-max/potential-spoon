---
name: sciviz-audit
description: "Turn research tables, JSON records or SQLite data into verified scientific figures, statistics, captions and a reproducible case-specific result. Use for 科研数据可视化、数据清洗、分组比较、相关性、数据库查询、论文图表、图件审计 and publication export. Reads the original task, data dictionary and output contract."
---

# SciViz Audit | 从源记录到可核对的图件

目标是直接完成当前案例并留下可复算材料。用实际数据执行代码。用案例要求的语言、文件名、精度和结构交付。任务书与原文件优先，示例只说明接口。所有脚本相对于本文件，离线运行。

## 1 先确认问题、材料和交付字段

在 Harbor 中，S 为 /skills/weekly-skill，C 为 /input/case.json，O 为 /app/output，在 /app/work 编写本案脚本和配置。其他环境用实际路径。先读原始 task.md、case.json、数据字典、附件和可用的 environment/resources.yaml。执行以下命令检查文件、真实表名、列、行数和合约。

~~~bash
S=/skills/weekly-skill
C=/input/case.json
O=/app/output
mkdir -p /app/work "$O" && cd /app/work
python "$S/scripts/case.py" inspect --case "$C" > inventory.json
~~~

- 从原任务列出检查清单，逐条对应问题、筛选、统计量、单位、交付字段及证据。特别核实嵌套 output_contract、原始 case_id、精度与枚举。检查器给出的键名只是候选。先保存有实际依据的阶段成果，预留时间做最后校验。
- 读取内联数组与真实文件。标签、常见示例库和网上版本不能代替本次快照。多份来源要核实版本、行数、键、值和重复次数。按字典区分样本、测量、类别编码、标识符和单位。无依据时不补单位、不推断组别，不以文件顺序代表时间。
- 数据库题必须实际打开数据库。先查 schema 与 COUNT，再做带参数的 SQL，并用原始记录独立复算关键数字。把实际 SQL、参数、表名、连接键、返回值、异常和来源写到证据中。详见 [接口](references/interface.md)。

## 2 做出结果并核验

按 [接口与示例](references/interface.md) 在工作区写 spec.json。选择实际题目要求的每一张图，按 [分析与出版检查](references/review.md) 处理重复、异常、误差与统计前提。单次可出多图。输入路径使用绝对路径，输出指定空目录。不要把示例数据或示例结论带入本案。

~~~bash
python "$S/scripts/run.py" --spec spec.json --case "$C" --out "$O"
~~~

如 O 已有材料，选 O 内新子目录作为分析目录，保留最终 result.json 在 O 根，绑定时写对相对路径。运行后检查 analysis.json、每图 changes.csv、statistics.json、audit.json、mapping.json 与真实预览。图不等于结论。写出数值、方向、差异大小、分母、局限和证据位置，区分关联与因果。核对标题、单位、坐标刻度、误差线、色标及图例，修复后重跑到新目录。

非模板任务（特定查询、清洗、变换、多表合并、回归、组合图、比例尺等）须在工作区编写并真实执行本案 Python/SQL，交付代码、输入与输出映射、检查和真实图件。可复用 scripts/checks.py 中 Audit、layout、verify_file。不要为适配脚本擅自改变任务。缺包时检查可用替代库，纯表计算可用 csv、sqlite3、statistics，图形可生成带原始坐标映射的真实 SVG。无法完成的部分明确记录。

## 3 最后按原合约交付

**run.py 的 result.json 只是阶段草稿，必须完成这一步。** 从本案结果构造 bind.json，字段、类型、嵌套与原合约逐一对应，可直接写真实分析和用 $from 取值。也可用本案代码直接写完整 result.json 后只运行 check。参见 [绑定示例](examples/bind.json)。

~~~bash
python "$S/scripts/case.py" finish --case "$C" --out "$O" --bind bind.json
python "$S/scripts/case.py" check --case "$C" --out "$O"
~~~

重新打开最终 JSON 和附件。每一个原字段都有本案实质内容，case_id 原样保留。按合约要求提供主结果、证据、变更、状态、不确定性、图注、可编辑材料和复跑命令。限制额外字段时把补充信息写入附件。将自编代码、查询和绑定文件一并保存到输出目录。三类问题分开说明：材料缺失、科学上无法判断、程序或查询失败。不要把空结果写成零或把结构校验等同于完成。只交付当前案例的结果，禁止填写推测的测评分数。
