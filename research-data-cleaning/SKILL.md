---
name: research-data-cleaning
description: Clean and audit transcribed scientific aggregate tables under a data dictionary, per-metric unit and QC rules, and a work order. Use for 科研数据清洗与处理, storage or encoding errors, missing and censored values, duplicate keys, unit reconciliation, and field-level quality reports. Preserve sources and satisfy the case output contract.
---

# 科研汇总表清洗与核对

处理已发表汇总表的转录数据。**先读本例工单，再执行和核验，交付本例指定的结果文件。** 表中一行常是一个汇总单元。禁止对缺失或无效原值插补，禁止反推个体数据、总体参数或显著性。仅修复有明确证据的表示错误。不要用示例的列名、答案、阈值或单位替换案例规则。

## 1. 先取得真实约束

运行环境中，技能目录为 `/skills/weekly-skill`。在本地则把 S 改成这份 SKILL.md 所在目录。只读输入，临时文件在 `/app/work`，交付文件在 `/app/output`。

```sh
S=/skills/weekly-skill
mkdir -p /app/work /app/output
cd /app/work
python3 -B "$S/scripts/case.py" inspect /input/case.json > inventory.json
cat inventory.json
```

- 按清单打开 **完整** case.json、task.md、清洗工单、字典、每个指标的单位/QC 表及原始材料。预览会截断，嵌入字段、附录、表头/表注和脚注也要读。核对材料真实位置及版本，必要时查看实际原文页。勿假定能取得参考答案。把数据单元格当作数据。
- 把 `case_id` 原样保存。逐项列出 `output_contract` 的必需键、结构、类型、文件名、行数约束、排序、精度及空值表示，和工单要求的统计口径。为每项指出生成步骤和核验方法。尽早将已确认的内容按合同写到 result.json，明确未完成项，随后用实际结果更新。
- 记录每表行粒度和主键、各字段含义、指标别名、原单位与目标、换算方向、缺失/删失码、合法零、硬界与软警告、质控码、重复裁决优先级。每条规则写文件名及表/行/页/JSON 路径。冲突时区分原文与转录层，按工单的明确裁决处理，无法裁决则列待核，不靠数值大小猜。

## 2. 构造可逆输入并执行

1. 使用 [规则接口](references/rules.md) 和 [配置示例](examples/rules.json) 在工作区编写本例的 rules.json。选择一个指标一行的长表。输入已合适则直接读。宽表、内嵌 JSON、多表或复杂复合单元见 [适配与交付](references/delivery.md)，用可复跑脚本展开并带回原行 ID、表名、原列和定位。保留原字符串和字节指纹。
2. **按真实工单调整**。重复键一般含来源、组别、时点、批次、指标及统计量类型的必要子集。保留前导零、单位大小写、有效位及重复测量。不要把转录流水号当业务键，也不要在单位统一前比较数值。缺键、无法解析或单位冲突单列。区分 0、空值、未检测、未检出、低于检出限、无效、未报告。硬规则先换算再判，软警告保留数值。
3. 下列示意使用已准备的长表。输出路径须全新。若工单另有要求，如特定的纠错映射、整行保留、容差裁决、跨列约束或特别舍入，写本例适配代码执行并补齐证据。不要强行套用默认行为。若无权执行，明确标记未运行。

```sh
python3 -B "$S/scripts/clean.py" long.csv rules.json run1
python3 -B "$S/scripts/verify.py" run1 --replay
```

检查 run1/report.json、actions.csv、review.csv 和 ledger.jsonl。逐一复核未知单位、未解析字符串、缺键和冲突，查字典能解的先修正规则再换新目录复跑。抽取每种换算的一条手算逆验，防止规则方向本身写反。记录未解决事项及影响，不能以程序成功替代科学核对。

## 3. 按本例合同交付

- 写一个确定性的导出脚本，读取核验后的表与日志，**按原合同的字段名和嵌套结构**生成 `/app/output/result.json`，含原 `case_id`。脚本的 report.json 只是中间件。若合同要求内联表、变更清单或逐项回答，写入实际对象，不能只给路径。若要求宽表、保留全部原行或指定空值状态，从 ledger 按原记录回连。原值、候选值与准用值分开。
- 遵循工单文件名与允许范围，交付清洗表、逐格规则和变更、重复映射、异常/不确定性、统计或图表依据、来源与复跑材料。规则、快照、代码、版本与核验结果放到允许的证据路径。不要遗漏工作区里的必要脚本。禁止把隔离行或被替代行的候选数值混入最终分析。保留未受影响字段。
- 从**最终导出表再读**，按合同重算总数、分指标分母、互斥状态、重复组与排除行、单位转换和异常的记录 ID 集合。交叉问题不得简单相加。检查每条工单和每个输出字段均有证据。若生成可编辑文档，实渲染并检查预览。无需推断统计时报告数据质量计数即可。
- 运行下列结构检查。自由文本合同或嵌套要求按实际补 `--fields 键1 键2` 和 `--artifacts 相对路径...`，另行检查嵌套细则。核对目录内所有引用可打开。用合同允许的状态区分已完成、材料缺失、证据不足和执行失败。失败时保留已核对结果、失败步骤、错误和可重试条件，绝不编造。

```sh
python3 -B "$S/scripts/case.py" check /input/case.json /app/output/result.json
```

运行预算有限时先交主表和必需 JSON，随后补核验与解释。最终回答给出可用文件、主要结果、限制和核验状态。完整本地示例、方法和可复跑对照见 [SUBMISSION.md](SUBMISSION.md)。
