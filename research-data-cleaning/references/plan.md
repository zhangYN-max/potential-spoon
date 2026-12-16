# 从工单到 plan.json

Python 3.10+ 标准库。所有路径按真实材料填写。`--case` 指向原 case.json，输入文件相对其所在目录。计划可以在工作区，rules 可以是内联对象，也可为相对计划的 JSON 文件。`--out` 须不存在或为空，`--check` 只读核对已经产生的目录。建议用 `python3 -B` 避免缓存文件混入。

## 一份可改写的长表计划

以下为虚构接口示意，切勿直接套用到正式数据。真实输入名、QC 含义、精度、主键和交付键由本例材料给定。

```json
{
  "tables":[{"file":"A.tsv","delimiter":"\t","columns":{"id":"row_id","group":"arm","metric":"test","value":"text","u":"unit_raw","ver":"version"}}],
  "sources":["task.md","dictionary.md","units.csv"],
  "rules":{
    "dictionary":"dictionary.md 表2","workorder":"task.md 条款3",
    "metric":"metric","value":"value","unit":"u","id":"id",
    "key":["group","metric"],"normalize":{"group":["strip","casefold"]},
    "ignore":["ver"],
    "prefer":{"column":"ver","order":["final","draft"],"evidence":"task.md 条款3"},
    "metrics":{"rate":{"target":"%","units":{"fraction":"100"},"hard":[0,100],
       "markers":{"ND":"not_detected"},"evidence":"units.csv 第2行"}}
  },
  "row_fields":{"source_id":"id","group":"key.group","value":"value","qc":"state","unit":"unit"},
  "bindings":{"cleaned_data":"rows","excluded":"excluded_ids","review":"review_ids",
              "audit":{"totals":"totals","source":"sources","log":"changes"}}
}
```

- **tables** 传文件名或对象数组。columns 从规范列名指向真实源列名，未指定时读入所有列。constants 仅注入可证实的固定表头信息，如表号、指标或单位；不得生成测量值。各表投影后列集合必须一致。省略的源列仍在 audit/original_rows.json，凡需在下游使用、参与判重或回连的列应显式映射。
- **sources** 传规则文档路径，至少一项。规则内嵌时可写 case.json。只列相关、允许交付的文件，均由审计目录保存副本及指纹。**rules** 见 [字段接口](rules.md)，case_id 由运行时读入。对于外部单位/QC 表，先验证 (指标, 源单位) 映射唯一，再用脚本逐行生成 metrics，保留来源行号、方向和该适配脚本。
- **row_fields** 只改变保留行导出列。省略时保留投影列，替换规范键、值与单位，加 _record、_state、_flags。定制时从行对象取值，必须有 value 或 value_text 或 fields.测量列。数字用 value，保留小数位的字符串用 value_text。可选 id、record、metric、state、unit、key.主键列、raw.源投影列、fields.规范列、location、action、flags、eligible、evidence、winner、edits。record 是投影表的逻辑号，原始定位用 location。
- **bindings** 把实际合同字段映射到运行结果，支持嵌套对象和路径数组。例 `{"quality_report":{"n":"totals.raw","by_metric":"metrics"}}`。合同行集名和类型须由 Agent 逐个确认。直接字段字典、字段名列表、required_fields、fields、properties 等能被探测。自由文本合同需手动填全 bindings。机器检查为结构子集，未覆盖正则、跨字段语义和所有 JSON Schema 规则。
- **notes** 用于人读工单后有出处的事实说明、限制、工单逐项核对表。例 `"notes":{"scope":"工单第2段仅汇总质控数量"}`，再绑定 `"assumptions":"notes.scope"`。不要用它代替实算结果。**status_map** 可按合同将已处理 completed 或有缺口 partial 映射到对应状态词，不得掩盖未决问题。返回码 3 的核验缺口必须修复或解释。
- **artifacts** 可改文件名。默认 clean=cleaned.csv，all=decisions.csv，quality=quality.json，groups=duplicates.json，changes=changes.jsonl，summary=quality.md。指定 wide 文件名可启用同表头原形回填。路径只能是单个文件名，不自动创造合同之外的嵌套文件结构。

## 宽表与嵌套记录

宽表示意替换 tables 中的一项。给出共享列和测量列映射，每个测量列恰好一次。逐列确认单位来自表头、行内列或脚注；同时声明量纲的固定单位和单位列会拒绝执行。

```json
{
  "file":"transcription.csv",
  "columns":{"id":"row","group":"arm"},
  "wide":[
    {"metric":"mass","value":"mass_raw","unit_column":"mass_unit"},
    {"metric":"rate","value":"pct","unit":"%"}
  ]
}
```

wide 的 metric 和 unit 均为字典依据的常量。可用 fields 将每列独立 QC 映射到相同规范列名。原形导出保留原行序与未改字段，对排除或隔离的测量单元留空；表头内含源单位时，另按工单更新表头并复核。换算后多列要求不同单位时不可共享一个输出单位列。条件、统计量、批次应纳入键。一个值需拆成多个分量时先用可复核代码解析，再建立原坐标与分量一对多映射。

内嵌 JSON 用 `{"file":"case.json","pointer":["materials",0,"rows"]}`，pointer 为空数组表示根数组。行键应一致，值为标量。定位中 JSON 的 record 从 0 开始，line_end 在 JSON 中为数组索引，CSV 逻辑行从 2 开始并记录实际结束行。JSON null 按空白进入规则，原 null 列另存，若 null 和空串语义不同须预先编码成不同的有据标识。CSV 表头、编码和字符必须严格解析，涉及歧义时先用 storage.py 留下证据。

## 结果路径词典

| 可绑定的路径 | 实际含义 |
|---|---|
| rows, selected, eligible | 自定义导出后的保留表、带全部细节的保留行、可用观测明细 |
| all_rows, excluded_rows, review_rows | 全部、重复排除、隔离的逐单元明细，非准用值的 value 为 null |
| excluded_ids, review_ids | 原 ID 数组。必须有 id 列且按工单可唯一定位，跨表重复 ID 应使用详细位置 |
| changes, groups, issue_records | 改动和标记的单元、完整重复组、按原因列出的投影记录号 |
| quality, totals, metrics, source_fields, states | 完整报告、总体守恒数、逐指标统计、原测量列明细、原始判定状态频次 |
| unit_checks, tables, sources, rules | 换算实例、输入表和字节证据、源文件哈希、解析后的本例规则 |
| status, uncertainty, verification, report | 执行状态、限制、文件复核结果、Markdown 报告 |
| artifacts, clean_path, quality_path, wide_rows | 文件名映射、主表路径、质量报告路径、可选原形投影 |
| notes.字段 | 由运行者根据当前材料写明的说明 |
| samples | 按状态、去向、问题标记、键变换和单位组合抽取的可复核记录，默认文件名 samples.csv，artifacts.samples 可改名 |

若工单要求的键没有默认绑定，工具会写 null，列明缺口并返回 3。请补充真实绑定。若要求独立剔除无效值、不同缺失编码、复杂跨列关系、统计或图表等任务，另写可运行的适配与复算脚本，勿篡改校验结果。金额或微量数值以十进制文本保留，结构化 value 按精确 JSON 数字输出；外部读取建议 parse_float=Decimal。

## 交付前最后核对

- 比对表头、字典与映射，确认没有遗漏应处理的测量列或文件。分母区分输入行数、测量单元数和保留数。可疑字符的字节区间从零开始，含左端不含右端，只列首 100 个候选及总量。
- 汇总原测量列的空值 ID 与最终保留表对账。核实每个工单条目和特殊来源均已覆盖。查找 "errors"、"binding_review"、"uncertainty"。无阻碍但确有异常的观测须如实留痕，不能为了完成状态而删除。
- 可在交付目录读取 manifest.json 中的 replay_argv，使用同版本 Python 在新位置复跑。备份快照保持不变。核验使用当前可信模块，不执行源数据中的代码。人工追加文件需要单独的生成步骤和哈希记录。
