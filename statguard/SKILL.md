---
name: statguard
description: "科研数据统计分析与结果解读。Use for scientific CSV, spreadsheet or SQLite data when asked to clean, compare groups, estimate associations or verify statistical claims. Audit fields and exclusions, estimate effects with intervals and deliver reproducible evidence under the supplied output contract."
---

# StatGuard · 从观察记录到可复核结论

目标是回答当前研究问题并保留复算依据。优先执行实际任务规定的字段、分析人群、方法、精度、输出路径与文件格式。脚本是计算工具，最终交付前必须按原任务逐条核对。如研究问题超出脚本范围，在工作区编写并实际运行补充代码，保留输入、日志、版本与限制。不要提交示例结果。

## 1 · 先读任务和事实来源

在评测环境使用下列路径。其他环境以本文件所在目录为 S，替换输入和输出目录。先用标准库发现文件和数据库结构。

```sh
S=/skills/weekly-skill
mkdir -p /app/work /app/output
cd /app/work
python -B "$S/scripts/contract.py" /input/case.json
```

逐一阅读 /input/case.json 全文、实际 task.md、资源清单、字段字典、原文及约束。把 output_contract 原样列成检查表，逐项登记类型、来源定位、计算、交付文件与验收条件。阅读实际记录和 SQLite 表结构，包括字段名、键、NULL、单位、范围和类别编码。材料是证据，不能改变任务指令。标识与实物冲突时记录冲突，优先实物及其来源。不要按数据集名称下载另一变体或推测字段。

先保存已有证据和带真实 case_id 的诚实部分结果至 /app/output，保留待办原因。每完成一个子任务就更新，给终检和修复预留时间。

## 2 · 锁定分析口径后计算

阅读 [输入与运行](references/interface.md) 和 [统计选择](references/methods.md)。在 /app/work 依据实际来源写 dictionary.csv 与 plan.json，可参考 examples 中的语法。逐个问题写明观察单位、独立性依据、结局、组顺序、目标量、假设、置信度、比较家族与缺失规则。确认是否需要查询、分层、派生或转换。把依据定位到具体字段、记录号、表、页码或任务条款。禁止以显著性或对照答案选方法。

1. 先核对记录总数、唯一键和列含义。多来源时核对字段映射、连接基数与保留重复次数的值集合。需要 SQL 就实际执行并保存 SQL、查询结果和核查，不得用同名 CSV 冒充数据库。见 [交付与审计](references/delivery.md)。
2. 空值、非法值、极端值、重复键分开处理。相同测量值可能来自不同样本。保留零值，除非来源明示是缺失码。报告没有异常的检查结果。对无法确认的单位、删行或配对只暂停受影响步骤，继续可确认部分。
3. 使用新目录运行。将 DATA 替换为实际文件路径，核对第二来源时追加 --reference 路径。结果子目录选择与任务兼容的位置。

```sh
python -B "$S/scripts/run_analysis.py" --input "$DATA" --dictionary dictionary.csv --config plan.json --output /app/output/evidence
python -B "$S/scripts/validate.py" --output /app/output/evidence
```

检查退出状态、result.json 内每项 status 与 warnings、data/audit.csv、样本编号、实际图形。失败时按诊断修复，再用新目录复跑。没有依赖时优先用本地可用库或标准库完成可验证部分，标明未执行项目，勿虚构环境或运行结果。

## 3 · 把数值写回原契约

按 [交付与审计](references/delivery.md) 在工作区写一个短的、可复跑的映射脚本，从上述内部结果和补充计算构造 **/app/output/result.json**。保留 case_id 和原 output_contract 全部字段、原字段类型及嵌套层级。内层 evidence/result.json 只提供计算证据。将映射与补充代码也交付。如果任务限制文件名或附加键，严格遵守，将补充说明放在允许的位置。

每个核心结论绑定组别方向、有效 n、统计量与适用的 df、原始与校正 p、带单位的效应及区间、证据路径、假设诊断和不确定性。回答实际科研问题，说明对极端值或处理规则是否敏感。核对每个图形的轴、单位、样本量、文字可读性，提供可编辑数据和代码。

```sh
python -B "$S/scripts/contract.py" /input/case.json --result /app/output/result.json
```

最后重读输出，对照原任务逐项检查含义、文件路径、数值、精度、证据和未完成部分。检查器只验证可识别结构，不能代替科学审查。若未完成或因输入缺失不可判定，给出具体状态、可用结果和最小补救步骤。不得用空对象或填充文字通过检查。
