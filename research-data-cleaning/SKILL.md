---
name: research-data-cleaning-v2
description: Repair and audit published aggregate-table transcriptions with a data dictionary, per-metric units, QC rules and a cleaning work order. Use for 科研数据清洗与处理, 编码故障, 缺失与异常, 重复裁决, quantified quality reports and reproducible case-specific result.json delivery. Preserve zero and censored values. No imputation or population inference.
---

# 科研汇总表清洗与交付

目标是完成当前案例的清洗工单，给出可直接使用的表，逐条解释从原单元到交付值的变化。正式工单、原始材料和 `output_contract` 决定交付口径。论文汇总单元不等于个体样本。禁止填补原始缺失或无效值、反推个体或推断总体。示例只说明接口。

## 先定位，再判定

在 Harbor 中执行下列只读检查。本地使用时将 S 换成本目录并替换输入、工作与输出路径。后续命令若另起终端，需重新设置 S。

```sh
S=/skills/weekly-skill
mkdir -p /app/work /app/output
cd /app/work
python3 -B "$S/scripts/case.py" inspect /input/case.json > inventory.json
cat inventory.json
```

1. 打开 **完整** case.json、task.md、工单、字典、指标单位表、质控表、表注及真实数据。预览会截断。检查嵌入材料与实际文件。必要时回看原论文对应页。只用实际给出的证据，不假定有标准答案文件。先确定分析粒度、每个字段的含义及主键，后处理数值。
2. 将工单拆成有编号的检查项。每项明确来源位置、规则、应生成的键或文件、可接受范围和验证方式。核对 `case_id`、输出键名、嵌套、行范围、类型、精度、空值、文件名和排序。材料不足时先保留有证据的部分，交代缺失材料与受影响范围。
3. 按需用 `python3 -B "$S/scripts/storage.py" 文件 --encoding utf-8-sig` 查看原始字节。核对 BOM、分隔符、列数、行尾、乱码和脚注。字节可往返只说明解码自洽。逐项根据真实字典判断，禁止盲目剥除非数字字符、批量改写符号或猜单位。

## 建立本例计划并实际运行

先看 [最小计划](examples/plan.json)、[字段配置](examples/rules.json) 和 [计划与输出映射](references/plan.md)。在工作区新建 plan.json，字段名及阈值全部来自当前输入。把 rules 内联最方便。遇到特殊含义查 [规则接口](references/rules.md)。

- **行与列**　一个源测量单元只进入一次。长表写列映射，宽表写 wide，内嵌记录写 pointer，多表逐一指定。保留原 ID、表号、行列、指标、组别、时点、批次以及均值、SD、SE 等统计分量。先检查字典关联是否唯一，不能将未匹配行静默丢弃。复杂原文、数据库、复合值或超出脚本的工单见 [材料适配](references/delivery.md)。
- **值与单位**　分开记录未测、未检出、低于检出限、缺失、无效和真实零。原始哨兵先于换算识别。按指标和来源规定换算方向，规范化后判上下界、整数与质控码。软警告保留，主观可疑值只标记。保留原有效位与未舍入值。含量纲的未知值不得当作默认单位。
- **重复**　流水号仅供定位。业务键包含区分真实实验条件所需的字段，避免把不同批次或不同统计量误合并。等价记录说明选谁及理由，冲突按明确的优先级处理。无合并依据时设置 `"duplicate_mode":"review_all"`，组内所有候选留待核。只有工单给出等价容差才启用。重复组、参与行、排除行分开计数。
- **输出绑定**　检查每个合同字段。`rows` 为保留的清洗表，`all_rows` 含全部源单元，`eligible` 为可用观测。若要求保留无效原行，选择对应集合，保持观测值为空，附原值与原因。需要内联时提供实际对象，要求文件路径时绑定相对路径。不要将候选值混入分析。

```sh
python3 -B "$S/scripts/deliver.py" --case /input/case.json --plan plan.json --out /app/work/run1
python3 -B "$S/scripts/deliver.py" --case /input/case.json --plan plan.json --out /app/work/run1 --check
```

一次运行会产出清洗表、逐行处置、质量报告、证据快照、代码和 result.json。尽早生成第一份可用结果。读 verification.json、quality.md、quality.json、decisions.csv 和原始工单。**退出码 0 仍可能有待核项**。3 表示结果已写出但合同有缺口，2 表示输入、执行或校验失败。查清错误，补充来源映射并换新目录运行。字段无法映射时写明确缺口，禁止以空壳声称成功。

## 最终核对并交付

先看 samples.csv。每个实际出现的状态、操作、规则标记、键规范化与单位组合都选取首条可定位实例。回看源材料，确认语义并记录抽查结论，不能将程序选出的样本直接称作人工复核通过。

- 核验源行数、展开单元数、每指标单位、语义缺失与保留空值的分母。按工单手算每种换算至少一个实例，对照原始字节或原表定位核查一条修复。逐组确认去重裁决。对未解析、未匹配、质控冲突和警告给出具体 ID、原因、影响及待核方式。遇到全空列、失败查询或材料缺失须分开说明。
- 把每项工单的来源、实际规则、记录 ID 集合、核验结果和未决事项写入合同指定位置。可通过 notes 和 bindings 附上执行者核实的内容。不要把脚本结构检查当作语义验证。若工单要求特殊列名、跨列一致性、容差、外部字典或其他计算，生成并交付适配脚本，重新读取最终输出逐项复算。统计限于获准的汇总核查。图表附作图数据与代码，可编辑文件需有真实渲染预览。
- 确认无遗漏后，若 `/app/output` 为空，用同一计划将上面两条命令的输出路径改为 `/app/output` 执行。若只准交指定文件，从核验目录按合同导出，保持引用完整。已有文件要先备份到工作区。确保最终 `/app/output/result.json` 可解析，含原 case_id 和所有原合同字段，不得只留在工作区。
- 最后运行 `python3 -B "$S/scripts/case.py" check /input/case.json /app/output/result.json`，必要时加 `--fields` 和 `--artifacts`。若合同为自然语言或包含特殊规则，另写针对性核对。交付最终文件和简短结论，说明哪些结果可用及其限制。时间紧时先保住已核实的主表与合同，剩余项诚实标为部分完成。
