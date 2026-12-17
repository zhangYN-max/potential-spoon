# 两种可选复核

两项独立启用。先确定主分析及其依据。只把同一批、同一版本、同一数据粒度的两个来源声明为镜像。只在存在有依据的备选规则时做敏感性分析。

## 在另一份数据上复算

下列示例展示计划字段。假定主表和只读 SQLite 的 units 表均有文本编号 sample、类别 zone、数值读数 mm 以及质检标记 qc。先按字典确认单位、哨兵和去留规则，替换为真实列名。

```json
{
  "case_id":"synthetic-sources",
  "sources":[
    {"id":"sheet","path":"units.csv"},
    {"id":"db","path":"readings.sqlite",
     "sql":"SELECT sample,zone,mm,qc FROM units ORDER BY sample",
     "mirror":{"fields":["sample","zone","mm","qc"],"numeric":["mm"]}}
  ],
  "columns":{"sample":{"type":"text"},"mm":{"type":"number","missing":["-99"],"unit":"mm"}},
  "rules":[{"op":"filter","field":"qc","test":"eq","value":"pass","reason":"仅合格记录"}],
  "summaries":[{"fields":["mm"],"by":["zone"]}],
  "contrasts":[{"id":"gap","y":"mm","group":"zone","levels":["West","East"]}],
  "crosscheck":{"source":"db"}
}
```

- crosscheck.source 指定第二来源的 id。源须为带 mirror 的 SQLite 查询或表。镜像字段包括实际标识符、分组、测量和规则用列。未提供唯一标识符时只能确认选定字段及次数一致。原记录没有可靠主键时，解释这一限制，避免用行序冒充个体标识。
- 导入先按原始值及出现次数比较。核对阶段从只读数据库快照重跑原查询，另行解析类型、单位、范围和筛选条件。按所选字段比较清洗后多重集，保留空值和重复次数，已声明为数值的字段按 14 位有效数字比较。镜像中每行的 __rid 对应本次查询返回顺序，复跑需显式稳定排序。原始差异即使被去重掩盖也会被报告。
- 在独立的内存 SQLite 表上执行 COUNT(*)、COUNT(列)、SUM 和 AVG。核对每个 summaries 分组的总数、有效数、缺测数、和与均值，并核对 contrasts 和 Welch 两组检验使用的均值差或均值比与 n。聚合数值相对容差 1e-10，绝对容差 1e-12。检验统计量及 p 值另由推断复核器检查。
- 支持字典清洗、dedup、require、filter 和仅标记的 outlier。遇到 join、主分析插补或依赖分布的统计离群删除会报告未覆盖，须另行保存独立计算脚本及结果。日期仅支持明确的 strptime 格式。实际数据库类型可能改变文本表示，如数值 -99.0 与文本 -99 的哨兵，需按证据统一。无适用汇总或比较时勿启用。

### 配对样本

tests 指定 method 为 paired 时，可以仅凭该检验启用 crosscheck。镜像需包含 pair、group、y 及清洗所需字段。SQL 按 pair 分组，先查所选两水平的缺失配对键与同键同水平冲突。重复行即使读数为空也会触发未决，不能擅自取最大值。两侧读数均有效才组成完整对。按 levels 第一项减第二项计算每对差值及其平均数，核对完整对数、未配齐对数、纳入行数和 membership.csv 的成员。robustness.json 中 crosscheck.effects 对应分析的 members 按键保存两侧镜像行号、读数和差值，incomplete_keys 保存未纳入的键。按同一顺序将 mirror.csv 导入空表，让 rowid 从 1 自增，即可重放 aggregate.json 内的配对 SQL。此项独立计算均差，Wilcoxon 的差值中位数不在此范围。

## 更换有争议的规则

将下列字段加入上面的计划。此处假设字典把待复检记录标成 review，允许单独评估纳入后的影响。

```json
{
  "sensitivity":[
    {"id":"include_review","analysis_id":"gap","reason":"按复检规则评估纳入待定记录的影响",
     "rules":[{"op":"filter","field":"qc","test":"isin","value":["pass","review"],"reason":"只改变待复检记录去留"}]}
  ]
}
```

每项提供不重复的 id、主分析 tests 或 contrasts 的 analysis_id、理由和**整份替换规则**。若其他规则不变需照录。空数组表示不施加额外 rules。每次从同一 aligned.csv 重新执行字段转换和该套规则，固定分组方向、比较指标、方法和单位。可用此路径比较插补、排重、排除或保留疑点的影响。

比较有效样本 n、效应及可估计的原始区间。delta 为备选减主分析，added、removed、modified 记录样本及字段变化。direction_changed 表示两项效应严格位于参照值两侧，差值参照 0，比例和优势比参照 1，无方向效应省略。分支仅重跑目标分析，其内部检验文件不得替代主分析的多重校正。区间不含规则选择的不确定性。若方向翻转或量级明显改变，在结论中说明口径依赖，不按显著性择优。

## 复查产物

- 查看 robustness.json 及 run.json 的 robustness 字段。交叉核对保留快照指纹、原查询、参数、分组和差异。robustness/mirror.csv 记录镜像清洗行，robustness/aggregate.json 记录列映射、聚合 SQL 及绑定值。按列映射将镜像清洗行以原类型装入内存表 obs，缺测写为 NULL。
- robustness/branch-分支名/ 保存备选规则对应的变化、步骤、清洗表、成员和检验文件。某分支失败时保留主结果和其他分支，整体标明未决。verify.py 可重跑核对并比对明细。失败先看 error、differences 和来源快照。无从判断时交付已核实部分并限制结论。
- 从 Skill 根目录运行 `python -B tests/test_robustness.py`，自动生成并清理临时合成案例，覆盖反序来源、同均值换样本、去重后掩盖原始差异、方向翻转、错误分支与证据损坏。
