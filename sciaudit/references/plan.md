# 如何写 plan.json

所有路径可用绝对路径或相对计划文件的路径。JSON 不接受重复键或非有限数。每个案例新建一个计划。以下短例说明语法，必须换成真实列名、文件、规则和单位。

```json
{
  "case_id": "synthetic-interface",
  "case": "/input/case.json",
  "task": "/input/task.md",
  "dictionary": "/input/dictionary.txt",
  "question": "各批次合格观测的温度分布如何？",
  "sources": [
    {"id":"sheet","path":"/input/obs.csv","rename":{"T":"temperature"}},
    {"id":"db","path":"/input/obs.db","sql":"SELECT serial, batch, temp AS temperature, qc FROM readings ORDER BY serial",
     "mirror":{"fields":["serial","batch","temperature","qc"],"numeric":["temperature"]}},
    {"id":"counts","path":"/input/obs.db","sql":"SELECT batch, COUNT(*) AS n, COUNT(temp) AS valid FROM readings WHERE qc=? GROUP BY batch ORDER BY batch","params":["ok"]}
  ],
  "columns": {
    "serial":{"type":"text"},
    "temperature":{"type":"number","unit":"K","missing":["-999"],"invalid":"fail"},
    "qc":{"allowed":["ok","reject"]}
  },
  "rules":[{"op":"filter","field":"qc","test":"eq","value":"ok","reason":"按字典只查合格观测"}],
  "summaries":[{"fields":["temperature"]},{"fields":["temperature"],"by":["batch"]}],
  "plots":[{"id":"batches","kind":"box","x":"batch","y":"temperature"}],
  "decisions":["字典第 2 节定义 -999；数据库 COUNT(temp) 仅排除 NULL，另核哨兵。"]
}
```

## 数据来源

- 必填 case_id、非空 sources。case、task、dictionary 为可选的真实文件路径，指定后进入快照。源和图表 id 用不重名的英文字母开头，后接字母、数字、下划线或连字符。保留双下划线开头字段给引擎。第一项为主表，其他项只查询、核对 mirror 或左联 join。查询型任务可直接以真实查询为主表。单独查询返回表在 raw/来源名.csv，映射前列名与 SQL 一致。
- CSV、TSV、.data 默认 UTF-8（可带 BOM），显式指定 encoding、单字符 sep。header 从 0 开始，无标题用 `"header":null,"names":["id","x","y"]`。空白行位置和各记录结束行对应 sources.json 的 line_ends 等字段。主键中的前导零保留。XLSX / XLSM 用 sheet 名或从 0 开始的序号，先检查公式缓存。JSON 用 pointer 如 /data/rows 指向记录数组，支持 JSONL。无标准扩展名时用 format。列表、嵌套对象和二进制字段需另行解包。
- SQLite 先查看 scan 的 tables。确认真实列、主外键、NULL、量纲、数据粒度和连接条件。提供 table 或单条只读 sql，可带 params。为复现行序优先 SELECT 明确字段与唯一排序键，固定列别名，记录 WHERE、GROUP BY、窗口、单位和分母。查询使用参数绑定。不要把 SQL 隐式转换的脏文本 0 当观测。COUNT(*) 与 COUNT(x) 分开，先核有效值再做平均。除法用浮点分子和 NULLIF(分母,0)，记录无定义数。WHERE 条件注意是否让 LEFT JOIN 变成内联。聚合行另给原始贡献行/可定位底表和相同筛选规则。查询失败查 sources.json 和 queries，空结果也须判断是合理空集还是失败。
- rename 是原始到标准列名的映射。第二表附 `"join":{"on":["sample"],"validate":"many_to_one"}` 或 one_to_one。按映射后的原始文本键精确左联，拒绝空键和扩行，先统一键并保留映射。重复列先改名。右表未匹配与左缺联记入 sources。mirror 在清洗前按 fields 的值及重复次数核对，不依赖行序。仅 numeric 中指定列按十进制数值等价，其余按文本。NULL 和空文本有区别，先核对编码。不同计量单位先显式换算或另写比对。发现差异查原始记录，禁止随意覆盖。附表 optional 为 true 时失败保留部分结果。
- 数据来源不一致时保留各自版本和数量。以问题指定的版本为准。材料指向同一组记录时分别计算关键 n、总和、分组均值，用 SQL 和表格两条路径核实。行不齐时输出左右差集并说明是否可解。不要下载其他版本替换现有数据。

## 字段和规则

默认文本，空串和数据库 NULL 视作缺失。columns 按书写顺序处理，每列依次 strip（可选）、missing 哨兵列表、type 转换、量纲转换、范围。规则在 join 后、rules 前。默认不识别 NA 一类有歧义的文本。type 可用 text、number、integer（检查原值整数）、date（必填 format，如 %Y-%m-%d，保留日期）。ID 不转浮点。invalid 可用 fail（默认）、drop、null。数值换算为原数 × factor + offset，记录 raw_unit、unit、label。min、max 均含边界，allowed 是解析后的值列表。range_action 默认 flag 并标记待确认，可选 fail、null、drop。若无字典，记录推断依据，保留原列与未确认项。

rules 按数组顺序执行，建议每步填 reason，先按题设确定排重、排除和填补顺序。

| 操作 | 示例与细节 |
|---|---|
| dedup | `{"op":"dedup","keys":["id"],"keep":"first"}`。省略 keys 按所有业务列判同，ignore 可排除导入流水号。按转换后的值判断。需按原值排重则先另做原始审计。键重复且内容冲突默认失败。仅当已按有据优先级排好序才可加 conflicts=ordered、reason 和 first/last。 |
| require | `{"op":"require","fields":["group","x"]}` 指定字段任一缺失则排除。仅个别指标要求完整就保留全表，用指标级分母。 |
| filter | `{"op":"filter","field":"x","test":"ge","value":0}` 只保留满足条件的非缺失行。支持 eq、ne、lt、le、gt、ge、isin。 |
| impute | `{"op":"impute","field":"x","method":"median","by":["group"],"reason":"任务明确要求组内中位数"}`。mean 或 median，省略 by 为全体。全缺组停止。保留未填补分析作敏感性对照。 |
| outlier | `{"op":"outlier","field":"x","method":"iqr","k":1.5,"by":["group"],"action":"flag"}`。线性四分位距界外，或 mad 使用中位数 ± k × 1.4826 × MAD（默认 k=3.5）。边界值保留。组内少于 4 个有效值或尺度为零标记未决。drop、null 需给 reason。 |

## 分析配置

- summaries 为数组，如 `[{"fields":["x","y"],"by":["group","phase"]}]`。省略 by 得全表结果。数值列须声明类型。类别频数通过 groupby.size(dropna=False) 或 SQL 分开算，保留未知类别。仅在可支持行独立与均值区间时设 independent_rows=true。
- tests 为数组，详见 [方法](methods.md)。plots 的每项填 id、kind、y、title。scatter 和 line 需 x，可加 by 分系列。hist 仅 y，可加 bins。box 和 mean_ci 用 x 分类。bar 需事先聚合，每类唯一。图表默认使用清洗表中绘图列齐全的观测，推断图用 analysis_id 关联检验成员。配对连线图可写 {"id":"profiles","kind":"paired","analysis_id":"D1","x":"visit","y":"reading","title":"Matched readings"}，D1 必须是相同字段的 paired 或 wilcoxon 分析。用 primary_id 指定报告首项，limitations 说明适用条件和不确定性。另见 [交付](delivery.md) 和 [双来源复算](robustness.md)。
- 只需比较均值时使用 `"contrasts":[{"id":"gap","group":"batch","levels":["B","A"],"y":"temperature","metric":"difference"}]`。按第一个组减第二个组，ratio 则为第一组均值除以第二组均值，零分母标记未决。温标等无绝对零点的量慎用比值。取值路径 /contrasts/0/value。此操作按组使用非缺失值，不代表个体内差异。
- question 和 decisions 是研究问题与决定依据，不会自动变成结论。用计算输出补上研究解释。原始约定未要求的统计与图不必强行追加。
- 配对图的 order 控制展示先后，例如 ["before","after"]。检验的 levels 控制差值方向，例如 ["after","before"]。二者可不同。直方图不等宽箱以频数除以箱宽作柱高，面积表示频数。
